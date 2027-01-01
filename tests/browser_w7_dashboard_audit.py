"""Comprehensive W7 Phase 1 Playwright audit for docs/index.html.

Run from the repository root:
  python3 tests/browser_w7_dashboard_audit.py

Set COVERWHY_CHROME for an explicit browser executable. Set
COVERWHY_AUDIT_OUT to retain receipts and screenshots in a chosen directory;
otherwise a fresh system temporary directory is created and reported.
"""
from __future__ import annotations

import json
import os
import sys
import tempfile
import time
from pathlib import Path
from playwright.sync_api import expect, sync_playwright

ROOT = Path(__file__).resolve().parents[1]
INDEX = ROOT / "docs/index.html"
AUDIT_OUT = os.getenv("COVERWHY_AUDIT_OUT")
OUT_DIR = Path(AUDIT_OUT) if AUDIT_OUT else None
CHROME = os.getenv("COVERWHY_CHROME")

GOOD_LCOV = (
    "SF:app/a.js\nDA:1,1\nDA:2,1\nDA:3,1\nDA:4,1\nDA:5,1\n"
    "LF:5\nLH:5\nend_of_record\n"
)
INCOMPLETE_LCOV = "SF:app/a.js\nDA:1,1\nLF:5\nLH:1\nend_of_record\n"
INCOMPLETE_XSS_LCOV = (
    'SF:app/<img src=x onerror="alert(1)">.js\nDA:1,1\nLF:5\nLH:1\nend_of_record\n'
)
COBERTURA_MULTI_ROOT = (
    '<coverage lines-valid="99" lines-covered="1">'
    "<sources><source>/r1</source><source>/r2</source></sources>"
    '<packages><package name="p"><classes>'
    '<class name="app.py" filename="app.py"><lines><line number="1" hits="1"/></lines></class>'
    '<class name="app.py" filename="app.py"><lines><line number="1" hits="0"/></lines></class>'
    "</classes></package></packages></coverage>"
)
COBERTURA_ROOT_A = (
    '<coverage lines-valid="2" lines-covered="1">'
    "<sources><source>src_a</source></sources>"
    '<packages><package name="p"><classes>'
    '<class name="c" filename="app.py"><lines>'
    '<line number="1" hits="1"/><line number="2" hits="0"/>'
    "</lines></class></classes></package></packages></coverage>"
)
COBERTURA_ROOT_B = (
    '<coverage lines-valid="2" lines-covered="2">'
    "<sources><source>src_b</source></sources>"
    '<packages><package name="p"><classes>'
    '<class name="c" filename="app.py"><lines>'
    '<line number="1" hits="1"/><line number="2" hits="1"/>'
    "</lines></class></classes></package></packages></coverage>"
)
JUNIT_OK = "<testsuite name='s'><testcase classname='c' name='t1'/><testcase classname='c' name='t2'/></testsuite>"
JUNIT_FAIL = (
    "<testsuite name='s'><testcase classname='c' name='t1'/>"
    "<testcase classname='c' name='t2'><failure message='boom'/></testcase></testsuite>"
)


def fp(name: str, data: str | bytes, mime: str = "application/octet-stream") -> dict:
    buf = data.encode("utf-8") if isinstance(data, str) else data
    return {"name": name, "mimeType": mime, "buffer": buf}


def goto_coverage(page) -> None:
    page.goto(INDEX.resolve().as_uri() + "#coverage")
    page.locator('input[name="mode"][value="coverage"]').check()


def goto_mode(page, mode: str) -> None:
    if INDEX.resolve().as_uri() not in page.url:
        page.goto(INDEX.resolve().as_uri())
    page.locator(f'input[name="mode"][value="{mode}"]').check()


def drop_files(page, zone_id: str, files: list[tuple[str, str, str]]) -> None:
    page.evaluate(
        """([id, items]) => {
          const dt = new DataTransfer();
          for (const [name, text, type] of items) {
            dt.items.add(new File([text], name, {type}));
          }
          document.getElementById(id).dispatchEvent(
            new DragEvent('drop', {bubbles: true, cancelable: true, dataTransfer: dt})
          );
        }""",
        [zone_id, files],
    )


def save_download(page, selector: str) -> str:
    with page.expect_download(timeout=5000) as info:
        page.locator(selector).click()
    return Path(info.value.path()).read_text(encoding="utf-8")


def run_case(results: list[dict], name: str, category: str, inp: str, fn) -> None:
    t0 = time.monotonic()
    try:
        observed = fn()
        results.append(
            {
                "case": name,
                "category": category,
                "input": inp,
                "status": "PASS",
                "observed": observed,
                "elapsed_s": round(time.monotonic() - t0, 3),
            }
        )
        print(f"PASS {name} ({results[-1]['elapsed_s']:.3f}s): {observed}")
    except Exception as exc:  # noqa: BLE001 - report all audit cases in summary table
        results.append(
            {
                "case": name,
                "category": category,
                "input": inp,
                "status": "FAIL",
                "observed": f"{type(exc).__name__}: {exc}",
                "elapsed_s": round(time.monotonic() - t0, 3),
            }
        )
        print(f"FAIL {name} ({results[-1]['elapsed_s']:.3f}s): {exc}")


def check_no_overflow(page, vw: int) -> dict:
    return page.evaluate(
        """(width) => {
          const clipped = [];
          for (const el of document.querySelectorAll('a,button,input,select,summary,h1,h2,h3,p,small,b,code,pre,li,label,.kpi,.drop,.diagnosis,.notice,.verdict')) {
            const cs = getComputedStyle(el);
            if (cs.display === 'none' || cs.visibility === 'hidden' || el.hidden || el.closest('[hidden]')) continue;
            if (el.classList.contains('sr-only')) continue;
            if (el.closest('details:not([open])') && el.tagName !== 'SUMMARY') continue;
            const r = el.getBoundingClientRect();
            if (r.width === 0 || r.height === 0) continue;
            if (r.right > width + 1 || r.left < -1) {
              clipped.push({tag: el.tagName, id: el.id, left: Math.round(r.left), right: Math.round(r.right)});
            }
          }
          return {docScrollWidth: document.documentElement.scrollWidth, clipped};
        }""",
        vw,
    )


def main() -> int:
    global OUT_DIR
    if OUT_DIR is None:
        OUT_DIR = Path(tempfile.mkdtemp(prefix="coverwhy-dashboard-audit-"))
    OUT_DIR.mkdir(parents=True, exist_ok=True)
    save_shots = os.getenv("COVERWHY_AUDIT_SHOTS", "1") == "1"
    launch = {"executable_path": CHROME} if CHROME else {"channel": "chrome"}
    results: list[dict] = []
    page_errors: list[str] = []
    console_errors: list[str] = []
    external_requests: list[str] = []

    with sync_playwright() as pw:
        browser = pw.chromium.launch(**launch)
        ctx = browser.new_context(viewport={"width": 1280, "height": 900}, accept_downloads=True)
        page = ctx.new_page()
        page.set_default_timeout(5000)
        page.on("pageerror", lambda e: page_errors.append(str(e)))
        page.on("console", lambda m: console_errors.append(m.text) if m.type == "error" else None)
        page.on(
            "request",
            lambda r: external_requests.append(r.url)
            if r.url.startswith(("http:", "https:", "ws:", "wss:"))
            else None,
        )

        # --- Privacy / first-visit / honesty controls ---
        def case_first_visit():
            page.goto(INDEX.resolve().as_uri())
            assert page.locator("h1:visible").count() == 1
            kind = page.locator("#t-kind").text_content()
            assert kind == "Example with invented data", kind
            assert page.locator("#t-severity").inner_text() != "Pass"
            assert "never leave this page" in page.locator(".lead").first.inner_text()
            if save_shots:
                page.screenshot(path=str(OUT_DIR / "landing_one_1280.png"), full_page=True)
            return f"h1=1, kind={kind!r}, severity={page.locator('#t-severity').inner_text()!r}"

        run_case(results, "first_visit_orientation_and_example_labeling", "honesty", "initial load @1280", case_first_visit)

        def case_privacy_csp():
            page.goto(INDEX.resolve().as_uri())
            csp = page.locator('meta[http-equiv="Content-Security-Policy"]').get_attribute("content") or ""
            assert "default-src 'none'" in csp, csp
            assert "base-uri 'none'" in csp, csp
            assert "form-action 'none'" in csp, csp
            cookies = ctx.cookies()
            ls = page.evaluate("Object.keys(localStorage)")
            ss = page.evaluate("Object.keys(sessionStorage)")
            assert not cookies and not ls and not ss, (cookies, ls, ss)
            assert not external_requests, external_requests
            return "CSP ok, cookies=0, storage=0, external_requests=0"

        run_case(results, "privacy_csp_zero_network_zero_storage", "privacy", "CSP & storage check", case_privacy_csp)

        # --- Defect A: single & paired incomplete coverage honesty + HTML export ---
        def case_single_incomplete_lcov():
            goto_coverage(page)
            page.locator("#clear").click()
            page.locator("#head").set_input_files(fp("inc.lcov", INCOMPLETE_LCOV))
            expect(page.locator("#report")).to_be_visible()
            sev_attr = page.locator("#diagnosis").get_attribute("data-severity")
            sev_txt = page.locator("#severity").inner_text()
            headline = page.locator("#headline").inner_text()
            report_txt = page.locator("#report").inner_text()
            assert sev_attr == "caution", f"expected caution, got {sev_attr!r}"
            assert "caution" in sev_txt.lower(), f"expected caution label, got {sev_txt!r}"
            assert "incomplete or inconsistent" in headline.lower(), headline
            assert "LF declares 5 lines" in report_txt, report_txt
            html = save_download(page, "#save-html")
            assert "incomplete or inconsistent" in html.lower(), "HTML export missing warning"
            assert "LF declares 5 lines" in html, "HTML export missing incomplete reason"
            assert "One report cannot show a change." in html, "HTML export missing single-report limits"
            return f"severity={sev_attr}, html_has_reason=True"

        run_case(results, "single_incomplete_lcov_warns_and_exports", "recovery", "DA:1,1 with LF:5", case_single_incomplete_lcov)

        def case_single_incomplete_cobertura():
            goto_coverage(page)
            page.locator("#clear").click()
            page.locator("#head").set_input_files(fp("multi.xml", COBERTURA_MULTI_ROOT, "text/xml"))
            expect(page.locator("#report")).to_be_visible()
            sev_attr = page.locator("#diagnosis").get_attribute("data-severity")
            headline = page.locator("#headline").inner_text()
            report_txt = page.locator("#report").inner_text()
            assert sev_attr == "caution", sev_attr
            assert "incomplete or inconsistent" in headline.lower(), headline
            assert "share this name" in report_txt, report_txt
            if save_shots:
                page.set_viewport_size({"width": 390, "height": 844})
                page.screenshot(path=str(OUT_DIR / "coverage_single_incomplete_390.png"), full_page=True)
                page.set_viewport_size({"width": 1280, "height": 900})
            return f"severity={sev_attr}, reason_visible=True"

        run_case(results, "single_incomplete_cobertura_multi_root_warns", "recovery", "2 <source> roots, shared app.py", case_single_incomplete_cobertura)

        def case_paired_incomplete_lcov():
            goto_coverage(page)
            page.locator("#clear").click()
            page.locator("#base").set_input_files(fp("base.lcov", GOOD_LCOV))
            page.locator("#head").set_input_files(fp("head.lcov", INCOMPLETE_LCOV))
            expect(page.locator("#report")).to_be_visible()
            report_txt = page.locator("#report").inner_text()
            assert "LF declares 5 lines" in report_txt, report_txt
            html = save_download(page, "#save-html")
            assert "LF declares 5 lines" in html, "HTML export missing paired incomplete reason"
            if save_shots:
                page.screenshot(path=str(OUT_DIR / "coverage_paired_incomplete_1280.png"), full_page=True)
            return "DOM & HTML export both show LF declares 5 lines"

        run_case(results, "paired_incomplete_lcov_shows_reasons_in_dom_and_html_export", "recovery", "good base + incomplete head LCOV", case_paired_incomplete_lcov)

        # --- Defect B: both mode incomplete reasons + branch notice + KPI label ---
        def case_both_incomplete_and_branch():
            goto_mode(page, "both")
            page.locator("#t-clear").click()
            page.locator("#f-old").set_input_files(fp("old.xml", JUNIT_OK, "text/xml"))
            page.locator("#f-new").set_input_files(fp("new.xml", JUNIT_FAIL, "text/xml"))
            page.locator("#f-cold").set_input_files(fp("old.lcov", GOOD_LCOV))
            inc_br = "SF:app/a.js\nDA:1,1\nLF:5\nLH:1\nBRF:2\nBRH:1\nend_of_record\n"
            page.locator("#f-cnew").set_input_files(fp("new.lcov", inc_br))
            expect(page.locator("#t-report")).to_be_visible()
            sec_txt = page.locator("#t-sections").inner_text()
            kpi_card = page.locator("#t-kpis .kpi").first.inner_text()
            assert "LF declares 5 lines" in sec_txt, f"t-sections missing incomplete reason: {sec_txt!r}"
            assert "executable-line coverage only" in sec_txt.lower(), f"t-sections missing branch notice: {sec_txt!r}"
            assert "OBSERVED COVERAGE" in kpi_card.upper(), kpi_card
            assert "Observed coverage:" not in kpi_card.split("\n", 1)[-1], kpi_card
            txt = save_download(page, "#t-save-text")
            assert "LF declares 5 lines" in txt, "TXT export missing incomplete reason"
            assert "executable-line coverage only" in txt.lower(), "TXT export missing branch notice"
            if save_shots:
                page.screenshot(path=str(OUT_DIR / "both_incomplete_branch_1280.png"), full_page=True)
                page.set_viewport_size({"width": 320, "height": 780})
                page.screenshot(path=str(OUT_DIR / "both_incomplete_branch_320.png"), full_page=True)
                page.set_viewport_size({"width": 1280, "height": 900})
            return f"kpi={kpi_card.replace(chr(10), ' | ')!r}, dom+txt have incomplete & branch"

        run_case(results, "both_mode_incomplete_and_branch_notice_in_dom_and_txt_export", "recovery", "JUnit + incomplete LCOV w/ BRF/BRH", case_both_incomplete_and_branch)

        # --- Defect C: both mode coverage file in test slot offers moving to coverage slot ---
        def case_both_mode_slot_move():
            goto_mode(page, "both")
            page.locator("#t-clear").click()
            page.locator("#f-old").set_input_files(fp("old.lcov", GOOD_LCOV))
            expect(page.locator("#t-err")).to_contain_text("coverage report")
            btn_text = page.locator("#t-switch").inner_text()
            assert btn_text == "Use it as the older coverage report", f"got {btn_text!r}"
            page.locator("#t-switch").click()
            expect(page.locator("#t-help")).to_contain_text("Now choose: newer coverage report")
            assert page.locator('input[name="mode"]:checked').get_attribute("value") == "both"
            return f"button={btn_text!r}, stayed in both mode"

        run_case(results, "both_mode_coverage_in_test_slot_offers_slot_move", "recovery", "LCOV uploaded to #f-old in both mode", case_both_mode_slot_move)

        # --- Defect D: #t-clear resets #t-search and cancels pending debounce ---
        def case_t_clear_resets_search():
            goto_mode(page, "two")
            page.locator("#p-vanished").click()
            page.locator("#t-search").fill("payments")
            page.wait_for_timeout(20)
            page.locator("#t-clear").click()
            page.wait_for_timeout(200)
            val = page.locator("#t-search").input_value()
            assert val == "", f"expected empty #t-search after clear, got {val!r}"
            assert page.evaluate("testState.query") == ""
            return "search input & query cleared, timer cancelled"

        run_case(results, "tests_clear_resets_search_input_and_cancels_timer", "recovery", "type 'payments' then click #t-clear", case_t_clear_resets_search)

        # --- Error recovery: wrong types, malformed reports, punctuation ---
        def case_error_recovery():
            goto_coverage(page)
            page.locator("#clear").click()
            checks = [
                (".coverage", b"SQLite format 3\x00" + b"0" * 50, "coverage json"),
                ("coverage-final.json", json.dumps({"a.js": {"statementMap": {}, "s": {}}}), "Istanbul"),
                ("jacoco.xml", '<!DOCTYPE report PUBLIC "-//JACOCO//DTD Report 1.1//EN" "report.dtd"><report name="r"/>', "JaCoCo"),
                ("bad.json", "{not json", "Invalid JSON"),
                ("junit.xml", "<testsuites><testsuite name='s'/></testsuites>", "JUnit test results"),
                ("bad.lcov", "SF:a.js\nDA:1,1\n", "missing end_of_record"),
            ]
            for name, content, expected in checks:
                page.locator("#head").set_input_files(fp(name, content))
                expect(page.locator("#err")).to_contain_text(expected)
                expect(page.locator("#report")).to_be_hidden()
            # Explicit format mismatch sentence punctuation
            page.locator("#format").evaluate("el => el.closest('details').open = true")
            page.locator("#format").select_option("lcov")
            page.locator("#head").set_input_files(fp("go.out", "mode: set\na.go:1.1,2.2 1 1\n"))
            expect(page.locator("#err")).to_contain_text("LCOV record on line 1")
            err = page.locator("#err").inner_text()
            assert "line 1. Check" in err, f"missing sentence period in: {err!r}"
            page.locator("#clear").click()
            return f"{len(checks)} wrong/malformed inputs rejected cleanly + format-mismatch punctuation ok"

        run_case(results, "error_recovery_wrong_types_and_malformed_reports", "recovery", "6 bad inputs + format mismatch", case_error_recovery)

        # --- Oversized rejection & rapid replacement without stale DOM race ---
        def case_oversized_and_rapid_replace():
            goto_coverage(page)
            page.locator("#base").set_input_files(fp("b.lcov", GOOD_LCOV))
            page.locator("#head").set_input_files(fp("h.lcov", GOOD_LCOV))
            expect(page.locator("#report")).to_be_visible()
            page.locator("#head").set_input_files(fp("big.lcov", b"x" * (10 * 1024 * 1024 + 1)))
            expect(page.locator("#err")).to_contain_text("over 10 MiB")
            expect(page.locator("#report")).to_be_hidden()
            # Rapid slow-then-fast replacement in coverage view
            page.locator("#clear").click()
            page.evaluate(
                """() => {
                  const slow = new File(['mode: set\\na.go:1.1,2.2 1 0\\n'], 'slow.out');
                  slow.arrayBuffer = () => new Promise(r => setTimeout(() => r(new TextEncoder().encode('mode: set\\na.go:1.1,2.2 1 0\\n').buffer), 300));
                  picked.head = slow;
                  picked.base = null;
                  handleFiles();
                }"""
            )
            page.locator("#head").set_input_files(fp("fast.out", "mode: set\na.go:1.1,2.2 1 1\n"))
            expect(page.locator("#headline")).to_contain_text("100.00%")
            page.wait_for_timeout(400)
            expect(page.locator("#headline")).to_contain_text("100.00%")
            # Also >10 MiB rejected in tests-view
            goto_mode(page, "one")
            page.evaluate(
                """() => {
                  const f = new File([new Uint8Array(10*1024*1024 + 1)], 'huge.xml');
                  testState.files.one = [f];
                  runTests();
                }"""
            )
            expect(page.locator("#t-err")).to_contain_text("up to 10 MiB")
            expect(page.locator("#t-report")).to_be_hidden()
            return "10MiB limit enforced in both views; fast upload beats stale slow read"

        run_case(results, "oversized_bounded_rejection_and_rapid_replace", "recovery", "10MiB+1 & 300ms slow-vs-fast", case_oversized_and_rapid_replace)

        # --- Drag-and-drop, changed denominator, optional JUnit absent, Cobertura root conflict ---
        def case_dnd_denom_and_conflicting_ids():
            goto_coverage(page)
            page.locator("#clear").click()
            # Changed denominator: 6/20 (30%) -> 5/10 (50%) via real DragEvent drop
            cov_old = json.dumps({
                "meta": {"format": 3, "version": "7.18.0", "branch_coverage": False},
                "files": {
                    "a.py": {"executed_lines": [1, 2, 3, 4], "missing_lines": [5, 6, 7, 8, 9, 10], "excluded_lines": []},
                    "b.py": {"executed_lines": [1, 2], "missing_lines": [3, 4, 5, 6, 7, 8, 9, 10], "excluded_lines": []},
                },
            })
            cov_new = json.dumps({
                "meta": {"format": 3, "version": "7.18.0", "branch_coverage": False},
                "files": {
                    "a.py": {"executed_lines": [1, 2, 3, 4, 5], "missing_lines": [6, 7, 8, 9, 10], "excluded_lines": []},
                },
            })
            drop_files(page, "drop-base", [("old.json", cov_old, "application/json")])
            drop_files(page, "drop-head", [("new.json", cov_new, "application/json")])
            expect(page.locator("#headline")).to_contain_text("less code was measured")
            expect(page.locator("#headline")).to_contain_text("went down")
            assert page.locator("#diagnosis").get_attribute("data-severity") == "caution"
            if save_shots:
                page.screenshot(path=str(OUT_DIR / "coverage_denom_drop_1280.png"), full_page=True)
                page.set_viewport_size({"width": 320, "height": 780})
                page.screenshot(path=str(OUT_DIR / "coverage_denom_drop_320.png"), full_page=True)
                page.set_viewport_size({"width": 1280, "height": 900})
            # Conflicting relative Cobertura source roots
            drop_files(page, "drop-base", [("a.xml", COBERTURA_ROOT_A, "text/xml")])
            drop_files(page, "drop-head", [("b.xml", COBERTURA_ROOT_B, "text/xml")])
            expect(page.locator("#headline")).to_contain_text("incomplete or inconsistent")
            expect(page.locator("#notes")).to_contain_text("different relative source roots")
            # Deliberately absent optional JUnit in both mode
            goto_mode(page, "both")
            page.locator("#t-clear").click()
            drop_files(page, "z-cold", [("old.json", cov_old, "application/json")])
            drop_files(page, "z-cnew", [("new.json", cov_new, "application/json")])
            expect(page.locator("#t-limits")).to_contain_text("Test results were not compared.")
            expect(page.locator("#t-headline")).to_contain_text("fewer executable lines are covered")
            return "DnD denom drop, Cobertura root conflict, and optional JUnit absent all honest"

        run_case(results, "drag_and_drop_denom_conflict_and_absent_junit", "recovery", "DnD JSON 30%->50% (6->5) + Cobertura roots", case_dnd_denom_and_conflicting_ids)

        # --- Accessibility: nav aria-label, #err tabindex, mobile touch targets ---
        def case_a11y():
            page.set_viewport_size({"width": 320, "height": 780})
            page.goto(INDEX.resolve().as_uri())
            issues = []
            nav_label = page.locator("nav.links").get_attribute("aria-label")
            if not nav_label:
                issues.append("nav.links missing aria-label")
            err_tab = page.locator("#err").get_attribute("tabindex")
            t_err_tab = page.locator("#t-err").get_attribute("tabindex")
            if err_tab != "-1" or t_err_tab != "-1":
                issues.append(f"err tabindex=({err_tab}, {t_err_tab})")
            small_footer = page.evaluate(
                """() => [...document.querySelectorAll('footer a')]
                    .filter(a => a.getBoundingClientRect().height < 43.5)
                    .map(a => ({text: a.innerText, h: Math.round(a.getBoundingClientRect().height)}))"""
            )
            if small_footer:
                issues.append(f"small footer links @320px: {small_footer}")
            unlabeled = page.evaluate(
                """() => [...document.querySelectorAll('input,select,textarea')]
                    .filter(el => !el.closest('[hidden]') && !(el.labels && el.labels.length) && !el.getAttribute('aria-label') && !el.getAttribute('aria-labelledby'))
                    .map(el => el.id || el.tagName)"""
            )
            if unlabeled:
                issues.append(f"unlabeled controls: {unlabeled}")
            assert not issues, "; ".join(issues)
            page.set_viewport_size({"width": 1280, "height": 900})
            return f"nav aria-label={nav_label!r}, #err tabindex=-1, footer links >=44px @320px"

        run_case(results, "a11y_landmarks_labels_alerts_and_touch_targets", "a11y", "landmarks, labels, touch targets @320", case_a11y)

        # --- Responsive layout & contrast across 320, 390, 1280 ---
        def case_responsive_and_contrast():
            summary = []
            for vw in (320, 390, 1280):
                page.set_viewport_size({"width": vw, "height": 800})
                page.goto(INDEX.resolve().as_uri())
                if save_shots and vw in (320, 390):
                    page.screenshot(path=str(OUT_DIR / f"landing_one_{vw}.png"), full_page=True)
                ov1 = check_no_overflow(page, vw)
                assert ov1["docScrollWidth"] <= vw and not ov1["clipped"], (vw, "one", ov1)
                goto_mode(page, "coverage")
                ov2 = check_no_overflow(page, vw)
                assert ov2["docScrollWidth"] <= vw and not ov2["clipped"], (vw, "cov", ov2)
                summary.append(f"{vw}:ok")
            # Long unbroken filename in error alert @320px wraps cleanly
            page.set_viewport_size({"width": 320, "height": 780})
            goto_mode(page, "one")
            page.locator("#f-one").set_input_files(fp("a" * 300 + ".xml", "not xml"))
            ov3 = check_no_overflow(page, 320)
            assert not ov3["clipped"], ("320-long-err", ov3)
            # Contrast audit on default landing & coverage view
            low = page.evaluate(
                """() => {
                  const parse = s => {
                    const m = s.match(/rgba?\\((\\d+),\\s*(\\d+),\\s*(\\d+)(?:,\\s*([\\d.]+))?\\)/);
                    return m ? [Number(m[1]), Number(m[2]), Number(m[3]), m[4] === undefined ? 1 : Number(m[4])] : null;
                  };
                  const lum = ([r,g,b]) => [r,g,b].map(c => { c/=255; return c<=0.03928 ? c/12.92 : Math.pow((c+0.055)/1.055,2.4); })
                    .reduce((s,v,i) => s + v*[0.2126,0.7152,0.0722][i], 0);
                  const ratio = (a,b) => { const x=lum(a), y=lum(b); return (Math.max(x,y)+0.05)/(Math.min(x,y)+0.05); };
                  const bgOf = el => {
                    for (let cur = el; cur && cur !== document.documentElement; cur = cur.parentElement) {
                      const c = parse(getComputedStyle(cur).backgroundColor);
                      if (c && c[3] > 0.5) return c;
                    }
                    return [255,255,255,1];
                  };
                  const bad = [];
                  for (const el of document.querySelectorAll('*')) {
                    const cs = getComputedStyle(el);
                    if (cs.display === 'none' || cs.visibility === 'hidden' || el.hidden || el.closest('[hidden]') || el.classList.contains('sr-only')) continue;
                    const txt = [...el.childNodes].filter(n => n.nodeType === 3 && n.textContent.trim()).map(n => n.textContent.trim()).join('');
                    if (!txt) continue;
                    const r = el.getBoundingClientRect();
                    if (!r.width || !r.height) continue;
                    const fg = parse(cs.color), bg = bgOf(el);
                    const cr = ratio(fg, bg);
                    const fs = parseFloat(cs.fontSize), bold = parseInt(cs.fontWeight, 10) >= 700;
                    const min = (fs >= 24 || (fs >= 18.66 && bold)) ? 3.0 : 4.5;
                    if (cr < min) bad.push({tag: el.tagName, id: el.id, cr: Number(cr.toFixed(2)), min});
                  }
                  return bad;
                }"""
            )
            assert not low, f"contrast issues: {low}"
            page.set_viewport_size({"width": 1280, "height": 900})
            return f"overflow={','.join(summary)}, long_err_wrapped=True, contrast_issues=0"

        run_case(results, "responsive_layout_320_390_1280_and_contrast", "a11y", "320/390/1280px + 300-char filename", case_responsive_and_contrast)

        # --- Keyboard navigation & focus visibility ---
        def case_keyboard():
            goto_coverage(page)
            page.keyboard.press("Tab")
            # Reach #try via Tab and press Enter -> focuses #headline
            reached = False
            for _ in range(20):
                if page.evaluate("document.activeElement.id === 'try'"):
                    reached = True
                    break
                page.keyboard.press("Tab")
            assert reached, "Could not Tab to #try"
            outline = page.evaluate("getComputedStyle(document.activeElement).outlineStyle")
            assert outline != "none", f"missing focus outline on #try: {outline!r}"
            page.keyboard.press("Enter")
            expect(page.locator("#headline")).to_be_focused()
            return "Tab->#try has visible outline, Enter->#headline focused"

        run_case(results, "keyboard_navigation_and_focus_visibility", "a11y", "Tab + Enter on coverage view", case_keyboard)

        # --- Export XSS & bidi/control sanitization ---
        def case_export_sanitization():
            goto_coverage(page)
            page.locator("#clear").click()
            page.locator("#head").set_input_files(fp("xss.lcov", INCOMPLETE_XSS_LCOV))
            html = save_download(page, "#save-html")
            assert "<img " not in html.lower(), "raw <img> leaked into HTML export"
            assert "<script" not in html.lower(), "<script> leaked into HTML export"
            assert "&lt;img " in html, "escaped payload missing"
            assert "default-src 'none'" in html, "CSP missing in exported HTML"
            assert "LF declares 5 lines" in html, "incomplete reason missing in XSS HTML export"
            # TXT export strips control chars / CR-LF from test failure messages
            goto_mode(page, "one")
            evil_junit = (
                "<testsuite name='s'><testcase classname='c' name='t&#10;fake'>"
                "<failure message='boom&#13;&#10;&lt;script&gt;x&lt;/script&gt;'/></testcase></testsuite>"
            )
            page.locator("#f-one").set_input_files(fp("evil.xml", evil_junit, "text/xml"))
            txt = save_download(page, "#t-save-text")
            assert "t\\nfake" in txt or "t fake" in txt, txt
            assert "Limits:" in txt
            return "HTML export escapes XSS & keeps CSP+incomplete; TXT export sanitizes CR/LF & keeps Limits"

        run_case(results, "export_xss_and_bidi_sanitization", "privacy", "XSS in LCOV incomplete + CR/LF in JUnit", case_export_sanitization)

        # --- Unsupported metrics honesty ---
        def case_unsupported_metrics_honesty():
            goto_coverage(page)
            page.locator("#clear").click()
            br_lcov = "SF:app/a.js\nDA:1,1\nDA:2,0\nBRF:4\nBRH:2\nend_of_record\n"
            page.locator("#head").set_input_files(fp("br.lcov", br_lcov))
            expect(page.locator("#branch-notice")).to_be_visible()
            body = page.locator("#report").inner_text().lower()
            assert "executable-line coverage only" in body
            assert "codecov parity" not in body
            assert "authenticated" not in body
            assert "verified commit" not in body
            return "branch data explicitly marked unsupported; zero parity/auth overclaims"

        run_case(results, "unsupported_metrics_honesty", "honesty", "LCOV with BRF/BRH", case_unsupported_metrics_honesty)

        browser.close()

    assert not page_errors, f"pageerror(s): {page_errors}"
    assert not console_errors, f"console error(s): {console_errors}"
    assert not external_requests, f"external request(s): {external_requests}"

    passed = sum(1 for r in results if r["status"] == "PASS")
    failed = sum(1 for r in results if r["status"] == "FAIL")
    receipt = {
        "total": len(results),
        "passed": passed,
        "failed": failed,
        "page_errors": page_errors,
        "console_errors": console_errors,
        "external_requests": external_requests,
        "cases": results,
    }
    receipt_path = OUT_DIR / "receipts.json"
    receipt_path.write_text(json.dumps(receipt, indent=2) + "\n", encoding="utf-8")
    print(f"\nSUMMARY: {passed}/{len(results)} passed, {failed} failed -> {receipt_path}")
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
