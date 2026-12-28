"""Real local-file browser harness for the product workbench.

Requires a preinstalled Playwright package and compatible browser. This
script does not install/download browsers and exits 3 when unavailable.
Run: python tests/browser_product_workbench.py --browser chromium
"""
from __future__ import annotations

import argparse
import json
from pathlib import Path
import sys
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
CANARY = "PRIVATE_CANARY_BROWSER_821"


def run(browser: Any) -> None:
    from playwright.sync_api import expect

    page = browser.new_page(viewport={"width": 390, "height": 844}, accept_downloads=True)
    errors: list[str] = []
    requests: list[str] = []
    page.on("pageerror", lambda e: errors.append(str(e)))
    page.on("console", lambda m: errors.append(m.text) if m.type == "error" else None)
    page.on("request", lambda r: requests.append(r.url))
    page.add_init_script("""(() => {
      const read = File.prototype.arrayBuffer;
      File.prototype.arrayBuffer = function() {
        if (this.name === 'slow.json') return new Promise(resolve => setTimeout(resolve, 180))
          .then(() => read.call(this));
        return read.call(this);
      };
    })();""")
    page.goto((ROOT / "docs/product-diagnostics-workbench.html").as_uri())
    assert page.title() == "CoverWhy local diagnostics workbench"
    assert page.locator("h1").inner_text() == "Understand what changed."
    # The native form-control list must name the report role; two identical
    # "Choose a file" names give no primary/secondary context when navigating
    # by controls. Keep visible and associated accessible labels together.
    for label, control in (
        ("Choose primary report file", "a-file"),
        ("Choose secondary report file", "b-file"),
        ("Allow narrow plain-text CI log scan for primary report", "a-raw"),
        ("Allow narrow plain-text CI log scan for secondary report", "b-raw"),
    ):
        named = page.get_by_label(label, exact=True)
        expect(named).to_have_count(1)
        expect(named).to_have_attribute("id", control)
    assert page.evaluate("() => document.documentElement.scrollWidth <= innerWidth")
    page.keyboard.press("Tab")
    expect(page.get_by_role("link", name="Skip to diagnostics", exact=True)).to_be_focused()
    page.keyboard.press("Enter")
    expect(page.locator("#main")).to_be_focused()
    # Native buttons and checkboxes are keyboard-operable.
    page.locator("#sample-pair").focus()
    page.keyboard.press("Enter")
    assert "Synthetic sample loaded" in page.locator("#a-status").inner_text()
    assert "withheld" in page.locator("#compare-status").inner_text()
    page.locator("#attested").focus()
    page.keyboard.press("Space")
    assert "Matching-line changes displayed" in page.locator("#compare-status").inner_text()
    assert "CI marker comparison" in page.locator("#compare-view").inner_text()
    page.locator("#compare-view summary").focus()
    page.keyboard.press("Enter")
    assert page.locator("#compare-view details").get_attribute("open") is not None

    # Preview must precede explicit download; exact reviewed text is the file.
    assert page.locator("#preview-panel").is_hidden()
    assert page.locator("#download").is_disabled()
    page.select_option("#export-select", "comparison")
    page.click("#prepare-export")
    preview = page.locator("#preview").input_value()
    assert "advisory only" in preview and "line references:" not in preview.lower()
    with page.expect_download() as dl:
        page.click("#download")
    download = dl.value
    assert download.suggested_filename == "coverwhy-diagnostic-summary.txt"
    assert download.path().read_text(encoding="utf-8").replace("\r\n","\n") == preview
    page.click("#sample-config")
    assert page.locator("#preview-panel").is_hidden()
    assert page.locator("#download").is_disabled()
    assert "Configuration template evidence" in page.locator("#a-view").inner_text()
    page.click("#sample-pr")
    assert "Review observations present" in page.locator("#a-status").inner_text()
    assert "missing" in page.locator("#a-view").inner_text().lower()
    # Upload a saved JSON report containing hostile text in a non-rendered,
    # bounded field. Names and hostile text must not reach visible output/DOM.
    evil = page.evaluate("() => JSON.parse(JSON.stringify(CW_WORKBENCH_SAMPLES.config))")
    evil["limits"].append("<img src='https://invalid.example/" + CANARY + "' onerror='window.INJECTED=1'>")
    page.locator("#a-file").set_input_files({"name": CANARY+".json", "mimeType": "application/json",
                                            "buffer": json.dumps(evil).encode()})
    expect(page.locator("#a-status")).to_contain_text("Saved evidence loaded")
    assert CANARY not in page.locator("#a-view").inner_text()
    assert CANARY not in page.locator("#a-status").inner_text()
    assert page.locator("#a-file").input_value() == ""
    assert not page.evaluate("() => Boolean(window.INJECTED)")
    assert page.locator("img").count() == 0
    # A stale asynchronous file read cannot overwrite a newer sample selection.
    page.locator("#a-file").set_input_files({"name":"slow.json","mimeType":"application/json",
                                             "buffer":json.dumps(evil).encode()})
    page.click("#sample-single")
    page.wait_for_timeout(220)
    assert "CI log diagnosis" in page.locator("#a-view").inner_text()

    # Use retrying locator assertions rather than a string wait expression,
    # which requires eval and can be rejected by the page's strict CSP.
    for name, raw, expected in (
        ("duplicate.json", b'{"schema":"a","schema":"b"}',
         "Invalid or unsupported saved report structure."),
        ("oversized.json", b" "*(512*1024+1),
         "File is empty or exceeds the 512 KiB browser limit; use the offline CLI."),
        ("bad-utf8.json", b"\xff",
         "This file is not valid UTF-8 text; use a supported offline export."),
        ("coverage.xml", b"<testsuite/>",
         "Raw coverage/XML input belongs on the linked coverage and test report page; this workbench did not analyze it."),
    ):
        page.locator("#a-file").set_input_files({"name":name,"mimeType":"application/octet-stream","buffer":raw})
        # Exact, distinct refusal messages prevent passing on a stale previous error.
        expect(page.locator("#a-status.error")).to_have_text(expected)
        assert page.locator("#a-view").inner_text() == ""
    # Real drop event; a raw CI log is only interpreted in the narrow opt-in.
    page.check("#a-raw")
    transfer = page.evaluate_handle("""(text) => {
      const d = new DataTransfer();
      d.items.add(new File([text], 'PRIVATE_CANARY_DROP.log', {type:'text/plain'})); return d;
    }""", "ModuleNotFoundError: No module named " + CANARY + "\n")
    page.dispatch_event("#a-drop", "drop", {"dataTransfer":transfer})
    expect(page.locator("#a-status")).to_contain_text("Saved evidence loaded")
    assert "Narrow CI log scan" in page.locator("#a-view").inner_text()
    assert CANARY not in page.locator("#a-view").inner_text()
    assert page.evaluate("() => document.documentElement.scrollWidth <= innerWidth")
    assert page.locator("input[id='a-file']").evaluate("(e) => e.labels.length") == 1
    assert page.locator("input[id='b-file']").evaluate("(e) => e.labels.length") == 1
    assert page.locator("#preview").evaluate("(e) => e.labels.length") == 1
    assert not [url for url in requests if url.startswith(("http:", "https:", "ws:", "wss:"))], requests
    assert not errors, errors
    page.close()


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--browser", choices=("chromium","firefox"), default="chromium")
    parser.add_argument("--executable", type=Path, help="existing browser binary; never downloaded")
    args = parser.parse_args()
    try:
        from playwright.sync_api import sync_playwright
    except ImportError:
        print("Native browser harness unavailable: Playwright is not installed.", file=sys.stderr)
        return 3
    with sync_playwright() as p:
        kind = p.chromium if args.browser == "chromium" else p.firefox
        executable = args.executable or Path(kind.executable_path)
        if not executable.is_file() and args.executable is None and args.browser == "chromium":
            executable = Path("/usr/lib/chromium/chromium")
        if not executable.is_file():
            print("Native browser harness unavailable: no existing browser executable.", file=sys.stderr)
            return 3
        options: dict[str, Any] = {"headless":True, "executable_path":str(executable)}
        if args.browser == "chromium":
            options["args"] = ["--no-sandbox"]
        browser = kind.launch(**options)
        try:
            run(browser)
            print(f"Native {args.browser}: file input/drop, preview/download, keyboard, mobile, no external requests passed.")
        finally:
            browser.close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
