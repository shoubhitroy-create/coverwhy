"""Real-browser checks of the test-report views. Run from the repository root."""
import json
import os
from pathlib import Path
import time

from playwright.sync_api import expect, sync_playwright

ROOT = Path(__file__).resolve().parents[1]
MESSAGES = ROOT / "tests/fixtures/junit_messages"
SHAPES = ROOT / "tests/fixtures/junit"


def xml(name, text):
    return {"name": name, "mimeType": "text/xml", "buffer": text if isinstance(text, bytes) else text.encode()}


def suite(*cases):
    return "<testsuite name='s'>" + "".join(cases) + "</testsuite>"


def ok(name):
    return f"<testcase classname='c' name='{name}'/>"


def bad(name, message):
    return f"<testcase classname='c' name='{name}'><failure message='{message}'/></testcase>"


def first_view(page):
    assert page.locator("h1:visible").count() == 1
    expect(page.locator("h1")).to_have_text("Find out what changed in your tests.")
    expect(page.locator("#t-headline")).to_contain_text("14 of 100 tests failed. 12 of them report the same error")
    expect(page.locator("#t-kind")).to_have_text("Example with invented data")
    expect(page.locator("#t-severity")).to_have_text("Failures found")  # words, not only colour
    expect(page.locator("#coverage-view")).to_be_hidden()
    expect(page.locator(".group").first).to_contain_text("12 tests")


def presets(page):
    for button, mode, words in (("#p-vanished", "two", "All 12 tests from tests.test_payments are missing"),
                                ("#p-both", "both", "Coverage rose from 71% to 78%, but fewer executable lines are covered"),
                                ("#p-failures", "one", "12 of them report the same error")):
        page.locator(button).click()
        expect(page.locator("#t-headline")).to_contain_text(words)
        assert page.locator("input[name=mode]:checked").get_attribute("value") == mode
        assert page.locator(button).get_attribute("aria-pressed") == "true"
        assert page.locator("#modes ~ .presets [aria-pressed=true]").count() == 1
        assert page.evaluate("document.documentElement.scrollWidth <= innerWidth")
    page.locator("#p-coverage").click()
    expect(page.locator("#headline")).to_contain_text("less code was measured")
    expect(page.locator("#tests-view")).to_be_hidden()
    assert page.locator("#p-coverage").get_attribute("aria-pressed") == "true"
    page.locator("#demo-regression").click()
    assert page.locator("#p-coverage").get_attribute("aria-pressed") == "false"
    page.locator("#p-both").click()
    # The status is read out in every view, so it must not sit inside a hidden one
    assert page.evaluate("$('sr-status').closest('[hidden]')") is None
    assert "Coverage rose" in page.locator("#sr-status").text_content()
    expect(page.locator("#t-sections")).to_contain_text("The reports do not show that one caused the other")


def keyboard(page):
    page.locator("input[name=mode]:checked").focus()
    page.keyboard.press("ArrowRight")
    page.locator("input[name=mode][value=one]").focus()
    page.keyboard.press("Space")
    expect(page.locator("#z-one")).to_be_visible()
    page.keyboard.press("ArrowDown")
    assert page.locator("input[name=mode]:checked").get_attribute("value") == "two"
    expect(page.locator("#t-headline")).to_contain_text("test_payments")


def uploads(page):
    page.locator("#p-failures").click()
    page.locator("#f-one").set_input_files(str(MESSAGES / "pytest.junit"))
    expect(page.locator("#t-kind")).to_have_text("Your reports")
    expect(page.locator("#t-headline")).to_contain_text("13 of 18 tests failed. 3 of them report the same error: ConnectionError")
    expect(page.locator("#t-headline")).to_be_focused()
    assert page.locator(".presets [aria-pressed=true]").count() == 0

    # A new bad file must remove the old result, not leave it standing
    for bad_file, words in ((xml("a.xml", "<testsuite"), "not readable XML"), (xml("b.xml", b""), "empty"),
                            (xml("c.xml", "<TestRun/>"), "TRX"), (xml("d.txt", "hello"), "not readable XML")):
        page.locator("#f-one").set_input_files(str(MESSAGES / "pytest.junit"))
        expect(page.locator("#t-report")).to_be_visible()
        page.locator("#f-one").set_input_files(bad_file)
        expect(page.locator("#t-err")).to_contain_text(words)
        expect(page.locator("#t-report")).to_be_hidden()
        assert page.evaluate("testState.result") is None
        assert page.locator("#sr-status").text_content() == ""

    # Zero tests and all skipped are not presented as success
    page.locator("#f-one").set_input_files(xml("e.xml", "<testsuites/>"))
    expect(page.locator("#t-headline")).to_contain_text("contains no tests")
    assert page.locator("#t-diagnosis").get_attribute("data-severity") == "caution"
    page.locator("#f-one").set_input_files(xml("e.xml", suite("<testcase classname='c' name='a'><skipped/></testcase>")))
    expect(page.locator("#t-headline")).to_contain_text("No test ran")
    assert page.locator("#t-diagnosis").get_attribute("data-severity") == "caution"

    # Contradictory declared outcomes and terminal evidence stay advisory;
    # a complete-looking list is not a successful test assessment.
    damaged = suite(ok("a")).replace("name='s'", "name='s' tests='1' skipped='1'")
    conflicting = suite("<testcase classname='c' name='a' status='failed'><skipped/></testcase>")
    for name, report, detail in (("damaged.xml", damaged, "skipped: 1 declared, 0 recorded"),
                                 ("conflict.xml", conflicting, "conflicting outcome evidence"),
                                 ("extra.xml", suite(ok("a")).replace("name='s'", "name='s' tests='0'"), "The report says 0 tests")):
        page.locator("#f-one").set_input_files(xml(name, report))
        expect(page.locator("#t-headline")).to_contain_text("prevents a complete assessment")
        expect(page.locator("#t-diagnosis")).to_have_attribute("data-severity", "caution")
        expect(page.locator("#t-sections")).to_contain_text(detail)
    page.locator("input[name=mode][value=two]").check()
    page.locator("#f-old").set_input_files(xml("old.xml", suite(ok("a"))))
    page.locator("#f-new").set_input_files(xml("damaged.xml", damaged))
    expect(page.locator("#t-headline")).to_contain_text("prevents a complete assessment")
    expect(page.locator("#t-headline")).not_to_contain_text("No test changed")
    expect(page.locator("#t-diagnosis")).to_have_attribute("data-severity", "caution")
    expect(page.locator("#t-sections")).to_contain_text("skipped: 1 declared, 0 recorded")
    page.locator("input[name=mode][value=one]").check()

    # Several files of one run, as Maven and Gradle write them
    page.locator("#f-one").set_input_files([xml("a.xml", suite(ok("a"))), xml("b.xml", suite(bad("b", "x"))), xml("pom.xml", "<project/>")])
    expect(page.locator("#t-headline")).to_contain_text("1 of 2 tests failed")
    expect(page.locator("#t-sections")).to_contain_text("1 file is not a test report and left out")

    # Two files may really be two runs
    page.locator("#f-one").set_input_files([xml("old.xml", suite(ok("a"))), xml("new.xml", suite(bad("a", "x")))])
    expect(page.locator("#t-offer")).to_contain_text("with new.xml as the older run")  # name order; nothing better is known
    page.get_by_role("button", name="Compare the two files").click()
    expect(page.locator("#t-headline")).to_contain_text("1 test was fixed")
    page.get_by_role("button", name="Swap older and newer").click()
    expect(page.locator("#t-headline")).to_contain_text("1 test fails that did not fail before")
    # With start times the older run is known, whatever the names are
    stamped = [xml(name, suite(body).replace("name='s'", f"name='s' timestamp='2026-01-0{day}T00:00:00'")) for name, day, body in (("after.xml", 2, bad("a", "x")), ("before.xml", 1, ok("a")))]
    page.locator("input[name=mode][value=one]").check()
    page.locator("#f-one").set_input_files(stamped)
    expect(page.locator("#t-offer")).to_contain_text("with before.xml as the older run (by the start times")
    page.get_by_role("button", name="Compare the two files").click()
    expect(page.locator("#t-headline")).to_contain_text("1 test fails that did not fail before")
    # Time zones count: 10:00+05:30 is before 06:00Z
    page.locator("input[name=mode][value=one]").check()
    page.locator("#f-one").set_input_files([xml(n, suite(ok("a")).replace("name='s'", f"name='s' timestamp='2026-01-05T{t}'")) for n, t in (("b.xml", "10:00:00+05:30"), ("a.xml", "06:00:00Z"))])
    expect(page.locator("#t-offer")).to_contain_text("with b.xml as the older run (by the start times")
    page.locator("#f-one").set_input_files([xml(n, suite(ok("a")).replace("name='s'", f"name='s' timestamp='2026-01-05T{t}'")) for n, t in (("b.xml", "10:00:00"), ("a.xml", "06:00:00Z"))])
    expect(page.locator("#t-offer")).to_contain_text("You can swap them afterwards")
    page.locator("#f-one").set_input_files([xml("a.xml", suite(ok("a"))), xml("b.xml", suite(ok("a"), ok("b"))[:-14])])
    expect(page.locator("#t-headline")).to_contain_text("incomplete")
    expect(page.locator("#t-offer")).to_be_hidden()
    # The filter counts tests, not names or sections; the keyboard stays in a list that grows
    page.locator("#f-one").set_input_files(xml("same.xml", suite(*[bad("same", "boom")] * 120)))
    expect(page.locator("#t-headline")).to_contain_text("All 120 tests failed")
    page.locator("#t-search").fill("same")
    expect(page.locator("#t-matches")).to_have_text("120 matches")
    page.get_by_role("button", name="Show more").first.press("Enter")
    assert page.evaluate("document.activeElement.tagName") == "LI"
    page.locator("#f-one").set_input_files(xml("two.xml", suite(bad("same", "x"), "<testcase classname='c' name='same'><skipped/></testcase>")))
    expect(page.locator("#t-headline")).to_contain_text("1 of 2 tests failed")
    page.locator("#t-search").fill("same")
    expect(page.locator("#t-matches")).to_have_text("2 matches")
    # Two class files of one run are not taken for two runs
    page.locator("input[name=mode][value=one]").check()
    page.locator("#f-one").set_input_files([xml("a.xml", suite(ok("a"))), xml("b.xml", suite(ok("b")))])
    expect(page.locator("#t-headline")).to_contain_text("2 tests")
    expect(page.locator("#t-offer")).to_be_hidden()
    # The browser's own file name follows examples
    page.locator("#p-failures").click()
    assert page.evaluate("$('f-one').files.length") == 0
    page.locator("input[name=mode][value=two]").check()
    page.locator("#t-clear").click()
    expect(page.locator("#t-report")).to_be_hidden()
    expect(page.locator("#h-old")).to_contain_text("Drop a file here")


def detection(page):
    page.locator("input[name=mode][value=one]").check()
    page.locator("#f-one").set_input_files(str(ROOT / "examples/head.out"))
    expect(page.locator("#t-err")).to_contain_text("this is a coverage report")
    page.get_by_role("button", name="Open it as a coverage report").click()
    expect(page.locator("#headline")).to_contain_text("80.00% of measured statements are covered")
    page.locator("input[name=mode][value=both]").check()
    page.locator("#f-cold").set_input_files(str(SHAPES / "pytest.base.junit"))
    expect(page.locator("#t-err")).to_contain_text("this is a test report")
    page.get_by_role("button", name="Use it as the older test run").click()
    expect(page.locator("#t-help")).to_contain_text("Now choose: newer test run")
    expect(page.locator("#t-report")).to_be_hidden()
    page.locator("#f-new").set_input_files(str(SHAPES / "pytest.head.junit"))
    expect(page.locator("#t-headline")).to_contain_text("did not fail before")
    expect(page.locator("#t-limits")).to_contain_text("Coverage was not compared")
    page.locator("#f-cold").set_input_files(str(ROOT / "examples/base.out"))
    expect(page.locator("#t-help")).to_contain_text("Now choose: newer coverage report")
    expect(page.locator("#t-report")).to_be_hidden()
    page.locator("#f-cnew").set_input_files(str(ROOT / "examples/head.out"))
    expect(page.locator("#t-headline")).to_contain_text("Coverage rose from 40% to 80%, but no more statements are covered")
    # Swapping two test runs must not touch the coverage files, which that view does not show
    page.locator("input[name=mode][value=two]").check()
    page.locator("#t-swap").click()
    page.locator("#t-swap").click()
    page.locator("#t-swap").click()
    page.locator("input[name=mode][value=both]").check()
    expect(page.locator("#t-headline")).to_contain_text("Coverage rose from 40% to 80%")
    page.locator("#t-swap").click()
    expect(page.locator("#t-headline")).to_contain_text("Coverage fell from 80% to 40%")
    page.locator("#t-swap").click()
    # A cut-off report is explained alone but never compared
    whole = (SHAPES / "pytest.head.junit").read_bytes()
    page.locator("#f-new").set_input_files(xml("cut.xml", whole[:-60]))
    expect(page.locator("#t-err")).to_contain_text("missing tests would look like removed tests")
    expect(page.locator("#t-report")).to_be_hidden()
    page.locator("#t-clear").click()


def hostile(page):
    page.locator("input[name=mode][value=one]").check()
    page.evaluate("window.hacked = 0")
    attack = "&lt;img src=x onerror=&quot;hacked=1&quot;&gt;&lt;/details&gt;&lt;script&gt;hacked=1&lt;/script&gt;"
    page.locator("#f-one").set_input_files(xml(attack[:20] + ".xml", "<testsuites>" + suite(bad(attack, attack)).replace("name='s'", f"name='{attack}'") + "</testsuites>"))
    expect(page.locator("#t-headline")).to_contain_text("<img src=x")
    page.evaluate("document.querySelectorAll('details').forEach(d => d.open = true)")
    assert page.evaluate("document.querySelectorAll('#t-report img, #t-report script').length") == 0
    page.wait_for_timeout(50)
    assert page.evaluate("window.hacked") == 0
    assert page.evaluate("document.documentElement.scrollWidth <= innerWidth")

    # Near the size limit, with every message different: must answer, and keep the page small
    row = "<testcase classname='c' name='t%d'><failure message='%s'/></testcase>"
    rows = [row % (i, f"value {i} " + "a1 " * 25) for i in range(60000)]
    started = time.monotonic()
    page.locator("#f-one").set_input_files(xml("big.xml", suite(*rows)))
    expect(page.locator("#t-headline")).to_contain_text("60000", timeout=60000)
    took = time.monotonic() - started
    nodes = page.evaluate("document.querySelectorAll('#t-report *').length")
    assert nodes < 5000, nodes
    page.locator("#t-search").fill("value 59999 ")
    expect(page.locator("#t-matches")).to_have_text("1 match", timeout=10000)
    print(f"60,000 different failures: {took:.1f} s, {nodes} elements")
    for text in ("(" * 200000, "a:" * 200000, "1.1.1.1:" * 100000, "/tmp/" * 100000, "\\ " * 200000, " " * 500000 + "x"):
        started = time.monotonic()
        page.locator("#f-one").set_input_files(xml("odd.xml", suite(f"<testcase classname='c' name='t'><failure message='{text}'>{text}</failure></testcase>")))
        expect(page.locator("#t-headline")).to_contain_text("1 of 1 test failed", timeout=20000)
        assert time.monotonic() - started < 8, text[:10]
    skips = [f"<testcase classname='c' name='t{i}'><skipped message='reason {i}'/></testcase>" for i in range(20000)]
    page.locator("#f-one").set_input_files(xml("skips.xml", suite(*skips)))
    expect(page.locator("#t-headline")).to_contain_text("20000", timeout=20000)
    assert page.evaluate("document.querySelectorAll('#t-report *').length") < 5000
    page.locator("#f-one").set_input_files(xml("url.xml", suite(f"<testcase classname='c' name='t'><skipped message='https://example.org/{'x' * 190}'/></testcase>")))
    expect(page.locator("#t-headline")).to_contain_text("No test ran")
    assert page.evaluate("[...document.querySelectorAll('#t-report summary')].every(e => e.scrollWidth <= innerWidth)")
    page.evaluate("""() => { const f = new File([new Uint8Array(11 * 1024 * 1024)], "huge.xml"); testState.files.one = [f]; runTests(); }""")
    expect(page.locator("#t-err")).to_contain_text("up to 10 MiB")
    expect(page.locator("#t-report")).to_be_hidden()


def newest_wins(page):
    """A slow first file must not replace the result of a later choice."""
    page.evaluate("""() => {
      const late = new File(["x"], "late.xml");
      late.arrayBuffer = () => new Promise(r => setTimeout(() => r(new TextEncoder().encode("<testsuite name='late'/>").buffer), 300));
      testState.files.one = [late]; runTests();
    }""")
    page.locator("#f-one").set_input_files(xml("now.xml", suite(ok("now"))))
    expect(page.locator("#t-headline")).to_contain_text("No failures recorded in 1 test")
    page.wait_for_timeout(500)
    expect(page.locator("#t-headline")).to_contain_text("No failures recorded in 1 test")


def downloads(page):
    page.locator("#p-vanished").click()
    with page.expect_download() as info:
        page.locator("#t-save").click()
    assert json.loads(info.value.path().read_text(encoding="utf-8"))["schema"] == "coverwhy.tests.compare"
    page.wait_for_timeout(200)
    with page.expect_download() as info:
        page.locator("#t-save-text").click()
    text = info.value.path().read_text(encoding="utf-8")
    assert text.startswith("All 12 tests from tests.test_payments") and "tests.test_payments::test_payment_12" in text
    page.locator("#p-failures").click()
    page.wait_for_timeout(200)
    with page.expect_download() as info:
        page.locator("#t-save-text").click()
    text = info.value.path().read_text(encoding="utf-8")
    assert "Its totals match the tests it lists" in text and "Slowest tests" in text
    page.locator("#p-vanished").click()
    page.locator("#t-search").fill("PAYMENT_1")
    expect(page.locator("#t-matches")).to_have_text("4 matches")
    page.locator("#t-search").fill("nothing like this")
    expect(page.locator("#t-matches")).to_contain_text("Tests that simply passed are not listed here")
    page.locator("#t-search").fill("")
    expect(page.locator("#t-sections")).to_contain_text("Newly skipped: 1")


def names_and_targets(page):
    """Every visible control has a name; on a touch screen it is at least 44 pixels high."""
    for mode in ("one", "two", "both"):
        page.locator(f"input[name=mode][value={mode}]").check()
        assert page.evaluate("""[...document.querySelectorAll('#tests-view button, #tests-view input, .presets button')]
            .filter(e => e.offsetParent && !(e.labels && e.labels.length) && !e.textContent.trim()).map(e => e.id)""") == []
        if page.viewport_size["width"] <= 640:
            assert page.evaluate("""[...document.querySelectorAll('.presets button, #t-clear, #t-search, .modes label, #t-report summary')]
                .filter(e => e.offsetParent && e.getBoundingClientRect().height < 43.5).map(e => e.id || e.textContent.slice(0, 30))""") == []


def main():
    executable = os.getenv("COVERWHY_CHROME")
    launch = {"executable_path": executable} if executable else {"channel": "chrome"}
    with sync_playwright() as play:
        browser = play.chromium.launch(**launch)
        for width in (320, 1100):
            page = browser.new_page(viewport={"width": width, "height": 780})
            failed, network = [], []
            page.on("pageerror", lambda error, seen=failed: seen.append(str(error)))
            page.on("console", lambda m, seen=failed: seen.append(m.text) if m.type == "error" else None)
            page.on("request", lambda r, seen=network: seen.append(r.url) if r.url.startswith(("http", "ws")) else None)
            page.goto((ROOT / "docs/index.html").as_uri())
            for check in (first_view, presets, keyboard, uploads, detection, hostile, newest_wins, downloads, names_and_targets):
                check(page)
            assert not failed, failed
            assert not network, network
            page.close()
        browser.close()
    print("Test-report views passed at 320px and 1100px; no network.")


if __name__ == "__main__":
    main()
