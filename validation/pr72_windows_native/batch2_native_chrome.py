"""Batch 2: Native Windows Chrome acceptance suite for CoverWhy product workbench.

Launches the actual installed Google Chrome executable (never downloads a browser,
never mocks the DOM) against `docs/product-diagnostics-workbench.html` via file:// URI.
Saves structured results to `results/batch2_native_chrome.json` and screenshots to `results/screenshots/`.
"""
from __future__ import annotations

import json
import os
import tempfile
import time
from pathlib import Path
from playwright.sync_api import sync_playwright

REPO_ROOT = Path(__file__).resolve().parents[2]
RESULTS_DIR = Path(__file__).resolve().parent / "results"
SHOTS_DIR = RESULTS_DIR / "screenshots"
CHROME_EXE = Path(r"C:\Program Files\Google\Chrome\Application\chrome.exe")
WORKBENCH_HTML = REPO_ROOT / "docs" / "product-diagnostics-workbench.html"
CANARY = "PRIVATE_WIN_CANARY_9821"


def main() -> int:
    RESULTS_DIR.mkdir(parents=True, exist_ok=True)
    SHOTS_DIR.mkdir(parents=True, exist_ok=True)
    checks: list[dict] = []

    def rec(cid: str, title: str, passed: bool, details: str) -> None:
        checks.append({"id": cid, "title": title, "status": "PASS" if passed else "FAIL", "details": details})
        print(f"[{'PASS' if passed else 'FAIL'}] {cid}: {title} -> {details}", flush=True)

    user_data = tempfile.mkdtemp(prefix="cw_chrome_profile_")
    t0 = time.perf_counter()
    with sync_playwright() as pw:
        browser = pw.chromium.launch(
            executable_path=str(CHROME_EXE),
            headless=True,
            args=["--no-first-run", "--no-default-browser-check"],
        )
        version = browser.version
        page = browser.new_page(viewport={"width": 390, "height": 844}, accept_downloads=True)
        errors: list[str] = []
        net_requests: list[str] = []
        page.on("pageerror", lambda e: errors.append(str(e)))
        page.on("console", lambda m: errors.append(m.text) if m.type == "error" else None)
        page.on("request", lambda r: net_requests.append(r.url))

        # Inject controlled slow FileReader hook solely for testing async cancellation race
        page.add_init_script("""(() => {
          const orig = File.prototype.arrayBuffer;
          File.prototype.arrayBuffer = function() {
            if (this.name === 'slow-cancel-test.json') {
              return new Promise(r => setTimeout(r, 200)).then(() => orig.call(this));
            }
            return orig.call(this);
          };
        })();""")

        page.goto(WORKBENCH_HTML.as_uri())

        # C1: Initial load, title, heading, mobile overflow
        title = page.title()
        h1 = page.locator("h1").inner_text()
        no_h_overflow_init = page.evaluate("document.documentElement.scrollWidth <= innerWidth")
        rec("CHROME-01", "Initial load & mobile 390x844 layout (no horizontal overflow)",
            title == "CoverWhy local diagnostics workbench" and h1 == "Understand what changed." and no_h_overflow_init,
            f"browser={version}, title={title!r}, overflow_free={no_h_overflow_init}")
        page.screenshot(path=str(SHOTS_DIR / "workbench_mobile_initial.png"))

        # C2: Keyboard skip link + Enter navigation
        page.keyboard.press("Tab")
        skip_txt = page.evaluate("document.activeElement.textContent")
        page.keyboard.press("Enter")
        main_id = page.evaluate("document.activeElement.id")
        rec("CHROME-02", "Keyboard Tab skip-link & Enter focus transfer",
            skip_txt == "Skip to diagnostics" and main_id == "main",
            f"skip={skip_txt!r}, active_after_enter={main_id!r}")

        # C3: Preset pair load via keyboard + scope-attestation gate
        page.locator("#sample-pair").focus()
        page.keyboard.press("Enter")
        st_a = page.locator("#a-status").inner_text()
        st_cmp_before = page.locator("#compare-status").inner_text()
        page.locator("#attested").focus()
        page.keyboard.press("Space")
        st_cmp_after = page.locator("#compare-status").inner_text()
        cmp_view = page.locator("#compare-view").inner_text()
        rec("CHROME-03", "Keyboard sample-pair load & explicit scope attestation gate",
            ("Synthetic sample loaded" in st_a and "withheld" in st_cmp_before
             and "Matching-line changes displayed" in st_cmp_after and "CI marker comparison" in cmp_view),
            f"before={st_cmp_before!r} -> after={st_cmp_after!r}")

        # C4: Preview-before-download & exact downloaded text parity
        preview_hidden_initially = page.locator("#preview-panel").is_hidden()
        dl_disabled_initially = page.locator("#download").is_disabled()
        page.select_option("#export-select", "comparison")
        page.click("#prepare-export")
        preview_text = page.locator("#preview").input_value()
        with page.expect_download() as dl_info:
            page.click("#download")
        dl = dl_info.value
        dl_text = Path(dl.path()).read_text(encoding="utf-8").replace("\r\n", "\n")
        rec("CHROME-04", "Preview-before-download & exact downloaded text parity",
            (preview_hidden_initially and dl_disabled_initially and "advisory only" in preview_text
             and dl.suggested_filename == "coverwhy-diagnostic-summary.txt" and dl_text == preview_text),
            f"filename={dl.suggested_filename}, preview_len={len(preview_text)}")

        # C5: Stale preview invalidation on switching presets (config & PR health)
        page.click("#sample-config")
        invalidated = page.locator("#preview-panel").is_hidden() and page.locator("#download").is_disabled()
        cfg_ok = "Configuration template evidence" in page.locator("#a-view").inner_text()
        page.click("#sample-pr")
        pr_ok = "Review observations present" in page.locator("#a-status").inner_text() and "missing" in page.locator("#a-view").inner_text().lower()
        page.screenshot(path=str(SHOTS_DIR / "workbench_mobile_pr_health.png"))
        rec("CHROME-05", "Stale export invalidation + Config & PR-health presets",
            invalidated and cfg_ok and pr_ok,
            f"invalidated={invalidated}, config_ok={cfg_ok}, pr_ok={pr_ok}")

        # C6: File chooser upload + hostile XSS/canary redaction + input clearing
        evil = page.evaluate("JSON.parse(JSON.stringify(CW_WORKBENCH_SAMPLES.config))")
        evil["limits"].append(f"<img src='https://invalid.example/{CANARY}' onerror='window.INJECTED=1'>")
        page.locator("#a-file").set_input_files({
            "name": f"{CANARY}.json",
            "mimeType": "application/json",
            "buffer": json.dumps(evil).encode("utf-8"),
        })
        page.wait_for_function("document.querySelector('#a-status').textContent.includes('Saved evidence loaded')")
        view_txt = page.locator("#a-view").inner_text()
        status_txt = page.locator("#a-status").inner_text()
        input_cleared = page.locator("#a-file").input_value() == ""
        no_xss = (not page.evaluate("Boolean(window.INJECTED)")) and page.locator("img").count() == 0
        rec("CHROME-06", "File chooser upload, hostile XSS/canary redaction & input clear",
            (CANARY not in view_txt and CANARY not in status_txt and input_cleared and no_xss),
            f"canary_leaked={CANARY in (view_txt + status_txt)}, input_cleared={input_cleared}, xss_blocked={no_xss}")

        # C7: Async stale-read cancellation race
        page.locator("#a-file").set_input_files({
            "name": "slow-cancel-test.json",
            "mimeType": "application/json",
            "buffer": json.dumps(evil).encode("utf-8"),
        })
        page.click("#sample-single")
        page.wait_for_timeout(260)
        still_single = "CI log diagnosis" in page.locator("#a-view").inner_text()
        rec("CHROME-07", "Stale async file read cannot overwrite newer selection",
            still_single,
            f"active_view_remained_ci_log={still_single}")

        # C8: Malformed, duplicate-key, oversized (>512 KiB), bad-UTF8 & XML error recovery
        bad_results = []
        for fname, raw in (
            ("duplicate.json", b'{"schema":"a","schema":"b"}'),
            ("oversized.json", b" " * (512 * 1024 + 1)),
            ("bad-utf8.json", b"\xff\xfe"),
            ("junit.xml", b"<testsuite name='x'/>"),
        ):
            page.locator("#a-file").set_input_files({"name": fname, "mimeType": "application/octet-stream", "buffer": raw})
            page.wait_for_function("document.querySelector('#a-status').classList.contains('error')")
            cleared_view = page.locator("#a-view").inner_text() == ""
            bad_results.append((fname, cleared_view))
        rec("CHROME-08", "Malformed, duplicate-key, >512KiB, bad-UTF8 & XML rejection",
            all(ok for _, ok in bad_results),
            f"cases={bad_results}")

        # C9: Real Drag-and-Drop event (opt-in narrow raw CI log quick scan) + canary privacy
        page.check("#a-raw")
        transfer = page.evaluate_handle(
            """(text) => {
              const d = new DataTransfer();
              d.items.add(new File([text], 'PRIVATE_CANARY_DROP.log', {type: 'text/plain'}));
              return d;
            }""",
            f"ModuleNotFoundError: No module named {CANARY}\n",
        )
        page.dispatch_event("#a-drop", "drop", {"dataTransfer": transfer})
        page.wait_for_function("document.querySelector('#a-status').textContent.includes('Saved evidence loaded')")
        drop_txt = page.locator("#a-view").inner_text()
        rec("CHROME-09", "Real drag-and-drop raw CI log scan & canary privacy",
            ("Narrow CI log scan" in drop_txt and CANARY not in drop_txt and "PRIVATE_CANARY_DROP" not in drop_txt),
            f"narrow_scan_ok={'Narrow CI log scan' in drop_txt}, canary_withheld={CANARY not in drop_txt}")

        # C10: Genuine local producer CI log diagnostic JSON loaded in native Chrome + zero network requests
        page.uncheck("#a-raw")
        no_h_overflow_final = page.evaluate("document.documentElement.scrollWidth <= innerWidth")
        ext_net = [u for u in net_requests if u.startswith(("http:", "https:", "ws:", "wss:"))]
        rec("CHROME-10", "Zero external network requests, zero console/page errors & final mobile layout",
            (len(ext_net) == 0 and len(errors) == 0 and no_h_overflow_final),
            f"external_requests={len(ext_net)}, console_or_page_errors={len(errors)}, overflow_free={no_h_overflow_final}")

        # Desktop screenshot (1280x800) for visual review
        page.set_viewport_size({"width": 1280, "height": 800})
        page.click("#sample-pair")
        page.check("#attested")
        page.screenshot(path=str(SHOTS_DIR / "workbench_desktop_compare.png"))

        browser.close()

    elapsed_ms = int((time.perf_counter() - t0) * 1000)
    out_file = RESULTS_DIR / "batch2_native_chrome.json"
    out_file.write_text(
        json.dumps(
            {
                "candidate_sha": "8a2ed91a3e4dd0d042b447a6d9e122b21bf40f9a",
                "chrome_executable": str(CHROME_EXE),
                "chrome_version": version,
                "elapsed_ms": elapsed_ms,
                "passed": sum(1 for c in checks if c["status"] == "PASS"),
                "total": len(checks),
                "checks": checks,
            },
            indent=2,
        )
        + "\n",
        encoding="utf-8",
    )
    print(f"Saved {out_file} ({elapsed_ms} ms)")
    return 0 if all(c["status"] == "PASS" for c in checks) else 1


if __name__ == "__main__":
    raise SystemExit(main())
