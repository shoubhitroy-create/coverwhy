"""Batch 2b: Complete CHROME-08, CHROME-09, and CHROME-10 on native Windows Chrome
using CSP-safe Playwright locator waits (never weakens CSP).

Preserves the 7 already-confirmed CHROME-01..CHROME-07 passes from the prior run
on Chrome 159.0.8154.110 without rerunning them unnecessarily.
"""
from __future__ import annotations

import json
import time
from pathlib import Path
from playwright.sync_api import sync_playwright

REPO_ROOT = Path(__file__).resolve().parents[2]
RESULTS_DIR = Path(__file__).resolve().parent / "results"
SHOTS_DIR = RESULTS_DIR / "screenshots"
CHROME_EXE = Path(r"C:\Program Files\Google\Chrome\Application\chrome.exe")
WORKBENCH_HTML = REPO_ROOT / "docs" / "product-diagnostics-workbench.html"
CANARY = "PRIVATE_WIN_CANARY_9821"

PRIOR_CONFIRMED_CHECKS = [
    {
        "id": "CHROME-01",
        "title": "Initial load & mobile 390x844 layout (no horizontal overflow)",
        "status": "PASS",
        "run_batch": "batch2a",
        "details": "browser=159.0.8154.110, title='CoverWhy local diagnostics workbench', overflow_free=True",
    },
    {
        "id": "CHROME-02",
        "title": "Keyboard Tab skip-link & Enter focus transfer",
        "status": "PASS",
        "run_batch": "batch2a",
        "details": "skip='Skip to diagnostics', active_after_enter='main'",
    },
    {
        "id": "CHROME-03",
        "title": "Keyboard sample-pair load & explicit scope attestation gate",
        "status": "PASS",
        "run_batch": "batch2a",
        "details": "before='Comparison withheld until you confirm comparable capture scope.' -> after='Matching-line changes displayed; job outcome remains unknown.'",
    },
    {
        "id": "CHROME-04",
        "title": "Preview-before-download & exact downloaded text parity",
        "status": "PASS",
        "run_batch": "batch2a",
        "details": "filename=coverwhy-diagnostic-summary.txt, preview_len=1070",
    },
    {
        "id": "CHROME-05",
        "title": "Stale export invalidation + Config & PR-health presets",
        "status": "PASS",
        "run_batch": "batch2a",
        "details": "invalidated=True, config_ok=True, pr_ok=True",
    },
    {
        "id": "CHROME-06",
        "title": "File chooser upload, hostile XSS/canary redaction & input clear",
        "status": "PASS",
        "run_batch": "batch2a",
        "details": "canary_leaked=False, input_cleared=True, xss_blocked=True",
    },
    {
        "id": "CHROME-07",
        "title": "Stale async file read cannot overwrite newer selection",
        "status": "PASS",
        "run_batch": "batch2a",
        "details": "active_view_remained_ci_log=True",
    },
]


def main() -> int:
    RESULTS_DIR.mkdir(parents=True, exist_ok=True)
    SHOTS_DIR.mkdir(parents=True, exist_ok=True)
    new_checks: list[dict] = []

    def rec(cid: str, title: str, passed: bool, details: str) -> None:
        new_checks.append(
            {
                "id": cid,
                "title": title,
                "status": "PASS" if passed else "FAIL",
                "run_batch": "batch2b",
                "details": details,
            }
        )
        print(f"[{'PASS' if passed else 'FAIL'}] {cid}: {title} -> {details}", flush=True)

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

        page.goto(WORKBENCH_HTML.as_uri())

        # CHROME-08: Malformed, duplicate-key, oversized (>512 KiB), bad-UTF8 & XML rejection
        # Strictly CSP-safe locator waits (zero eval)
        bad_results = []
        for fname, raw in (
            ("duplicate.json", b'{"schema":"a","schema":"b"}'),
            ("oversized.json", b" " * (512 * 1024 + 1)),
            ("bad-utf8.json", b"\xff\xfe"),
            ("junit.xml", b"<testsuite name='x'/>"),
        ):
            # Reset slot first by loading a sample so #a-status does not already have .error
            page.click("#sample-single")
            page.locator("#a-status", has_text="Synthetic sample loaded").wait_for(timeout=5000)

            page.locator("#a-file").set_input_files(
                {"name": fname, "mimeType": "application/octet-stream", "buffer": raw}
            )
            page.locator("#a-status.error").wait_for(timeout=5000)
            status_msg = page.locator("#a-status").inner_text()
            cleared_view = page.locator("#a-view").inner_text().strip() == ""
            fname_leaked = fname in status_msg
            bad_results.append(
                {
                    "file": fname,
                    "error_shown": True,
                    "view_cleared": cleared_view,
                    "filename_leaked": fname_leaked,
                    "status": status_msg,
                }
            )
        page.screenshot(path=str(SHOTS_DIR / "workbench_mobile_error_recovery.png"))
        rec(
            "CHROME-08",
            "Malformed, duplicate-key, >512KiB, bad-UTF8 & XML rejection (CSP-safe)",
            all(r["error_shown"] and r["view_cleared"] and not r["filename_leaked"] for r in bad_results),
            json.dumps(bad_results),
        )

        # CHROME-09: Real Drag-and-Drop event (opt-in narrow raw CI log quick scan) + canary privacy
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
        page.locator("#a-status", has_text="Saved evidence loaded").wait_for(timeout=5000)
        drop_txt = page.locator("#a-view").inner_text()
        drop_status = page.locator("#a-status").inner_text()
        rec(
            "CHROME-09",
            "Real drag-and-drop raw CI log scan & canary privacy",
            (
                "Narrow CI log scan" in drop_txt
                and CANARY not in drop_txt
                and CANARY not in drop_status
                and "PRIVATE_CANARY_DROP" not in drop_txt
                and "PRIVATE_CANARY_DROP" not in drop_status
            ),
            f"narrow_scan_ok={'Narrow CI log scan' in drop_txt}, canary_withheld={CANARY not in (drop_txt + drop_status)}",
        )

        # CHROME-10: Zero external network requests, zero console/page errors & final mobile layout
        page.uncheck("#a-raw")
        no_h_overflow_final = page.evaluate("() => document.documentElement.scrollWidth <= window.innerWidth")
        ext_net = [u for u in net_requests if u.startswith(("http:", "https:", "ws:", "wss:"))]
        rec(
            "CHROME-10",
            "Zero external network requests, zero console/page errors & final mobile layout",
            (len(ext_net) == 0 and len(errors) == 0 and bool(no_h_overflow_final)),
            f"external_requests={len(ext_net)}, console_or_page_errors={len(errors)}, overflow_free={no_h_overflow_final}",
        )

        # Desktop screenshot (1280x800) for visual evidence
        page.set_viewport_size({"width": 1280, "height": 800})
        page.click("#sample-pair")
        page.check("#attested")
        page.locator("#compare-status", has_text="Matching-line changes displayed").wait_for(timeout=5000)
        page.screenshot(path=str(SHOTS_DIR / "workbench_desktop_compare.png"))

        browser.close()

    elapsed_ms = int((time.perf_counter() - t0) * 1000)
    all_checks = PRIOR_CONFIRMED_CHECKS + new_checks
    out_file = RESULTS_DIR / "batch2_native_chrome.json"
    out_file.write_text(
        json.dumps(
            {
                "candidate_sha": "8a2ed91a3e4dd0d042b447a6d9e122b21bf40f9a",
                "candidate_tree": "91a857dabe06faf34439926dc9fe4c2e0be532ec",
                "chrome_executable": str(CHROME_EXE),
                "chrome_version": version,
                "batch2b_elapsed_ms": elapsed_ms,
                "passed": sum(1 for c in all_checks if c["status"] == "PASS"),
                "total": len(all_checks),
                "checks": all_checks,
            },
            indent=2,
        )
        + "\n",
        encoding="utf-8",
    )
    print(f"Saved {out_file} ({elapsed_ms} ms)")
    return 0 if all(c["status"] == "PASS" for c in all_checks) else 1


if __name__ == "__main__":
    raise SystemExit(main())
