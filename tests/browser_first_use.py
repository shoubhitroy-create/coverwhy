"""Real-browser checks for a keyboard or touch first visit. Run from the repository root."""
import os
from pathlib import Path

from playwright.sync_api import expect, sync_playwright

ROOT = Path(__file__).resolve().parents[1]


def test_mobile_flow(page):
    expect(page.locator("#headline")).to_contain_text("less code was measured")
    assert page.evaluate("""document.querySelector('#headline').compareDocumentPosition(
        document.querySelector('#change')) & Node.DOCUMENT_POSITION_FOLLOWING""")
    assert page.locator("#diagnosis").get_attribute("data-severity") == "caution"
    expect(page.locator("#report .pos,#report .fill.good")).to_have_count(0)
    expect(page.locator("#jump-to-result")).to_be_hidden()
    for selector in ("#try", "#demo", "#demo-counts", "#clear", "#more-examples summary"):
        assert page.locator(selector).bounding_box()["height"] >= 44, selector
    assert page.evaluate("document.documentElement.scrollWidth <= innerWidth")
    # Same files can contain different amounts of measured code. File list != measurement scope.
    page.locator("#demo-counts").click()
    expect(page.locator("#kpis .kpi").filter(has=page.get_by_text("File list", exact=True))).to_contain_text("Unchanged")
    expect(page.locator("#headline")).to_contain_text("counts changed")
    assert "Negative impact only" in page.locator("#lbl-reg").text_content()

    head = page.get_by_label("Current report (after the change)", exact=False)
    base = page.get_by_label("Previous report (before the change)", exact=False)
    head.set_input_files(str(ROOT / "examples/head.out"))
    jump = page.get_by_role("button", name="View this report’s totals")
    expect(jump).to_be_visible()
    jump.focus()
    page.keyboard.press("Enter")
    expect(page.locator("#headline")).to_be_focused()
    expect(page.locator("#next-step")).to_contain_text("Add a previous report")
    base.set_input_files(str(ROOT / "examples/base.out"))
    expect(jump).to_be_hidden()
    expect(page.locator("#headline")).to_be_focused()
    expect(page.locator("#headline")).to_contain_text("less code was measured")

    # A valid test report is not a coverage report; don't send users hunting XML parsers.
    head.set_input_files({"name": "results.xml", "mimeType": "application/xml",
                          "buffer": b'<testsuites><testsuite name="example"/></testsuites>'})
    expect(page.get_by_role("alert")).to_contain_text("Current report:")
    expect(page.get_by_role("alert")).to_contain_text("coverwhy-tests previous.xml current.xml")
    expect(page.locator("#report")).to_be_hidden()
    expect(jump).to_be_hidden()

    # Same filename/extension is not evidence of JUnit; do not show JUnit-specific advice.
    head.set_input_files({"name": "results.xml", "mimeType": "application/xml",
                          "buffer": b"<unrelated/>"})
    expect(page.get_by_role("alert")).to_contain_text("How to make a report")
    expect(page.get_by_role("alert")).not_to_contain_text("coverwhy-tests")
    head.set_input_files({"name": "unknown.txt", "mimeType": "text/plain", "buffer": b"an ordinary note"})
    expect(page.get_by_role("alert")).to_contain_text("original coverage report")
    expect(page.locator("#report")).to_be_hidden()
    head.set_input_files(str(ROOT / "examples/head.out"))
    expect(page.locator("#report")).to_be_visible()
    expect(page.get_by_role("alert")).to_be_empty()
    page.get_by_role("button", name="Clear uploads").click()
    expect(jump).to_be_hidden()
    expect(page.locator("#report")).to_be_hidden()


def test_lcov_notes(page):
    folder = ROOT / "tests/fixtures/lcov/dart"
    base, head = page.locator("#base"), page.locator("#head")
    base.set_input_files(str(folder / "dart-run-a.info"))
    head.set_input_files(str(folder / "dart-run-b-relative.info"))
    expect(page.locator("#notes")).to_contain_text("same project-relative paths")
    assert page.evaluate("state.lastReport.before") == [8, 18]
    assert page.evaluate("state.lastReport.after") == [5, 18]
    assert sorted(page.evaluate("[...new Set(state.lastReport.files.map(r => r.scope))]")) == ["base-only", "head-only"]
    page.locator("#clear").click()
    contents = (b"SF:lib/main.dart\nDA:1,1\nDA:2,0\nend_of_record\n"
                b"SF:lib/main.dart\nDA:2,0\nDA:3,1\nend_of_record\n")
    head.set_input_files({"name": "coverage.info", "mimeType": "text/plain", "buffer": contents})
    expect(page.locator("#notes")).to_contain_text("Repeated relative source paths")
    assert page.evaluate("state.lastReport.total") == [2, 3]
    # Ambiguous source-map roots must not trigger remediation instructions meant for local paths.
    assert page.evaluate("lcovSourcePathStyle('webpack:///src/app.js')") is None
    assert page.evaluate("lcovSourcePathStyle('D:relative.c')") is None
    assert page.evaluate("lcovSourcePathStyle('C:/src/app.c')") == "absolute"


def test_cobertura_sources(page):
    folder = ROOT / "tests/fixtures/cobertura/producers"
    page.locator("#clear").click()
    page.locator("#base").set_input_files(str(folder / "coverlet-tests-a.xml"))
    page.locator("#head").set_input_files(str(folder / "coverlet-tests-b.xml"))
    expect(page.locator("#notes")).to_contain_text("No file paths match")
    assert sorted(page.evaluate("[...new Set(state.lastReport.files.map(r => r.scope))]")) == ["base-only", "head-only"]
    page.locator("#base").set_input_files(str(folder / "coverlet-merged.xml"))
    expect(page.locator("#kind")).to_contain_text("YOUR REPORTS")
    expect(page.locator("#notes")).not_to_contain_text("No file paths match")


def main():
    executable = os.getenv("COVERWHY_CHROME")
    launch = {"executable_path": executable} if executable else {"channel": "chrome"}
    with sync_playwright() as playwright:
        browser = playwright.chromium.launch(**launch)
        try:
            for width in (320, 390):
                page = browser.new_page(viewport={"width": width, "height": 780}, has_touch=True)
                failed = []
                network = []
                page.on("pageerror", lambda error, seen=failed: seen.append(str(error)))
                page.on("request", lambda req, seen=network: seen.append(req.url) if req.url.startswith(("http:", "https:")) else None)
                page.goto((ROOT / "docs/index.html").as_uri() + "#coverage")
                test_mobile_flow(page)
                test_lcov_notes(page)
                test_cobertura_sources(page)
                assert not failed, failed
                assert not network, network
                page.close()
            print("First-use, touch, keyboard, upload recovery, and LCOV path hints passed at 320px and 390px; no network.")
        finally:
            browser.close()


if __name__ == "__main__":
    main()
