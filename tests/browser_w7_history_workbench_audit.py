"""Comprehensive native Chromium UX & regression audit for W7 local UIs.

Audits:
- docs/history.html (against real coverwhy_history.py CLI exports AS-IS)
- docs/product-diagnostics-workbench.html + workbench.js + workbench.css

Saves screenshots and a JSON receipt to the explicitly selected --out-dir,
or a fresh system temporary directory if omitted. Use --executable or
COVERWHY_CHROME to select an installed browser executable.
Exits non-zero if any assertion fails.
"""
from __future__ import annotations

import argparse
import json
import os
from pathlib import Path
import sqlite3
import subprocess
import sys
import tempfile
import time
from typing import Any

from playwright.sync_api import expect, sync_playwright

ROOT = Path(__file__).resolve().parents[1]

CONTRAST_JS = """() => {
  function parseRGB(s) {
    const m = s.match(/rgba?\\((\\d+),\\s*(\\d+),\\s*(\\d+)(?:,\\s*([\\d.]+))?\\)/);
    if (!m) return null;
    return [+m[1], +m[2], +m[3], m[4] === undefined ? 1 : +m[4]];
  }
  function lum([r, g, b]) {
    const c = [r, g, b].map(v => {
      v /= 255;
      return v <= 0.04045 ? v / 12.92 : Math.pow((v + 0.055) / 1.055, 2.4);
    });
    return 0.2126 * c[0] + 0.7152 * c[1] + 0.0722 * c[2];
  }
  function effectiveBg(el) {
    let cur = el;
    while (cur) {
      const bg = parseRGB(getComputedStyle(cur).backgroundColor);
      if (bg && bg[3] > 0.99) return bg;
      cur = cur.parentElement;
    }
    return [255, 255, 255, 1];
  }
  const low = [];
  for (const el of document.querySelectorAll(
    'h1,h2,h3,h4,h5,p,a,button,label,span,dt,dd,summary,footer,li,b,strong,small,code'
  )) {
    if (el.disabled || el.closest('[hidden]')) continue;
    const r = el.getBoundingClientRect();
    if (r.width === 0 || r.height === 0) continue;
    const txt = Array.from(el.childNodes)
      .filter(n => n.nodeType === 3)
      .map(n => n.textContent.trim())
      .join('');
    if (!txt) continue;
    const st = getComputedStyle(el);
    const fg = parseRGB(st.color);
    const bg = effectiveBg(el);
    if (!fg || !bg) continue;
    const l1 = Math.max(lum(fg), lum(bg));
    const l2 = Math.min(lum(fg), lum(bg));
    const ratio = (l1 + 0.05) / (l2 + 0.05);
    const fs = parseFloat(st.fontSize);
    const min = (fs >= 24 || (fs >= 18.66 && parseInt(st.fontWeight, 10) >= 700)) ? 3.0 : 4.5;
    if (ratio < min) {
      low.push({
        tag: el.tagName,
        cls: el.className,
        text: txt.slice(0, 48),
        ratio: +ratio.toFixed(2),
        fg: st.color,
        bg,
      });
    }
  }
  return low;
}"""


def make_file(name: str, data: bytes | str | dict[str, Any], mime: str = "application/json") -> dict[str, Any]:
    if isinstance(data, dict):
        buf = json.dumps(data).encode("utf-8")
    elif isinstance(data, str):
        buf = data.encode("utf-8")
    else:
        buf = data
    return {"name": name, "mimeType": mime, "buffer": buf}


def build_history_exports(td: Path) -> dict[str, Any]:
    db = td / "history.sqlite"
    ctx = ["--project", "demo-service", "--branch", "main", "--scope", "unit-linux-py312"]

    def cli(*args: object) -> dict[str, Any]:
        proc = subprocess.run(
            [sys.executable, "-B", str(ROOT / "coverwhy_history.py"), *map(str, args)],
            capture_output=True,
            text=True,
            check=False,
            timeout=60,
        )
        assert proc.returncode == 0, (args, proc.stderr)
        return json.loads(proc.stdout)

    def w(name: str, content: str) -> Path:
        p = td / name
        p.write_text(content, encoding="utf-8")
        return p

    base = w(
        "base.info",
        "TN:\nSF:a.py\nDA:1,1\nDA:2,0\nLF:2\nLH:1\nend_of_record\n"
        "SF:b.py\nDA:1,1\nDA:2,0\nLF:2\nLH:1\nend_of_record\n",
    )
    shrank_zero_gain = w(
        "shrank.info",
        "TN:\nSF:a.py\nDA:1,1\nLF:1\nLH:1\nend_of_record\n",
    )
    # Coverage % rises (50% -> 60%) with covered +1 (2->3) while measured drops (4->5? no, 10->5)!
    wide_base = w(
        "wide_base.info",
        "TN:\nSF:a.py\n" + "".join(f"DA:{i},{1 if i <= 4 else 0}\n" for i in range(1, 11)) + "LF:10\nLH:4\nend_of_record\n",
    )
    shrank_pos_gain = w(
        "shrank_pos.info",
        "TN:\nSF:a.py\n" + "".join(f"DA:{i},{1 if i <= 5 else 0}\n" for i in range(1, 7)) + "LF:6\nLH:5\nend_of_record\n",
    )
    more_files = w(
        "more.info",
        "TN:\nSF:a.py\nDA:1,1\nDA:2,1\nLF:2\nLH:2\nend_of_record\n"
        "SF:b.py\nDA:1,1\nLF:1\nLH:1\nend_of_record\n"
        "SF:c.py\nDA:1,0\nLF:1\nLH:0\nend_of_record\n",
    )
    warn = w("warn.info", "TN:\nSF:x.py\nDA:1,1\nLF:1\nLH:0\nend_of_record\n")
    go = w("cover.out", "mode: set\nx.go:1.1,1.3 12 1\n")
    pass_xml = w(
        "pass.xml",
        '<testsuite name="s" tests="3"><testcase classname="C" name="a"/>'
        '<testcase classname="C" name="b"/><testcase classname="C" name="c"><skipped/></testcase></testsuite>',
    )
    fail_xml = w(
        "fail.xml",
        '<testsuite name="s" tests="3"><testcase classname="C" name="a"><failure message="boom"/></testcase>'
        '<testcase classname="C" name="b"><error message="err"/></testcase><testcase classname="C" name="c"/></testsuite>',
    )
    part_xml = w("part.xml", '<testsuite name="s" tests="5"><testcase classname="C" name="a"/></testsuite>')

    cli("init", "--db", db)

    def rec(
        run: str,
        ts: str,
        cov: Path | None = None,
        tests: Path | None = None,
        complete: bool = True,
        ref: bool = False,
        ci: str = "failed",
        commit: str = "a" * 40,
        scope_ctx: list[str] = ctx,
    ) -> None:
        args: list[object] = [
            "record", "--db", db, *scope_ctx, "--run-id", run, "--commit", commit,
            "--observed-at", ts, "--ci-state", ci,
        ]
        if cov is not None:
            args += ["--coverage", cov]
        if tests is not None:
            args += ["--tests", tests]
        if cov is None and tests is None:
            args += ["--no-reports"]
        if complete:
            args += ["--complete"]
        if ref:
            args += ["--reference"]
        cli(*args)

    # Mixed rich export (26 runs -> lands on page 2, hiding page 1 gaps unless summarized!)
    rec("01-base", "2026-01-01T00:00:01Z", base, pass_xml, ref=True, ci="passed", commit="1" * 40)
    rec("02-scope-shrank", "2026-01-01T00:00:02Z", shrank_zero_gain, fail_xml, ci="failed", commit="2" * 40)
    rec("03-missing-gap", "2026-01-01T00:00:03Z", complete=False, ci="unknown", commit="3" * 40)
    rec("04-incomplete", "2026-01-01T00:00:04Z", warn, part_xml, ci="failed", commit="4" * 40)
    rec("05-unattested", "2026-01-01T00:00:05Z", shrank_zero_gain, pass_xml, complete=False, ci="passed", commit="5" * 40)
    rec("06-go", "2026-01-01T00:00:06Z", go, pass_xml, ci="passed", commit="6" * 40)
    rec("07-go-repeat", "2026-01-01T00:00:07Z", go, pass_xml, ci="passed", commit="6" * 40)
    rec("08-lcov-files-changed", "2026-01-01T00:00:08Z", more_files, pass_xml, ci="passed", commit="8" * 40)
    rec("09-tied-a", "2026-01-01T00:00:09Z", shrank_zero_gain, pass_xml, ci="passed", commit="9" * 40)
    rec("09-tied-b", "2026-01-01T00:00:09Z", base, pass_xml, ci="passed", commit="9" * 40)
    for i in range(10, 26):
        rec(f"{i:02d}-run", f"2026-01-01T00:00:{i:02d}Z", shrank_zero_gain, pass_xml, ci="passed", commit="a" * 40)
    mixed = cli("trend", "--db", db, *ctx)
    empty = cli("trend", "--db", db, *ctx, "--until", "2026-01-01T00:00:01Z")
    baseline_resp = cli("baseline", "--db", db, *ctx, "--family", "coverage", "--format", "lcov", "--before", "2026-01-01T00:00:10Z")

    # Separate scope: positive covered gain with shrinking denominator (4/10 -> 5/6)
    pos_ctx = ["--project", "demo-service", "--branch", "main", "--scope", "shrink-pos-gain"]
    rec("p1-base", "2026-01-02T00:00:01Z", wide_base, pass_xml, ref=True, ci="passed", commit="b" * 40, scope_ctx=pos_ctx)
    rec("p2-shrank-pos", "2026-01-02T00:00:02Z", shrank_pos_gain, pass_xml, ci="passed", commit="c" * 40, scope_ctx=pos_ctx)
    shrink_pos = cli("trend", "--db", db, *pos_ctx)

    # Separate scope: file count changed with no denominator shrink (base 2 files 2/4 -> more_files 3 files 3/4)
    fc_ctx = ["--project", "demo-service", "--branch", "main", "--scope", "file-count-change"]
    rec("f1-base", "2026-01-03T00:00:01Z", base, pass_xml, ref=True, ci="passed", commit="d" * 40, scope_ctx=fc_ctx)
    rec("f2-more-files", "2026-01-03T00:00:02Z", more_files, pass_xml, ci="passed", commit="e" * 40, scope_ctx=fc_ctx)
    file_count = cli("trend", "--db", db, *fc_ctx)

    # Separate scope: latest run follows an earlier timestamp tie (latest itself not tied, delta IS ambiguous_time)
    at_ctx = ["--project", "demo-service", "--branch", "main", "--scope", "after-tie"]
    rec("t1-a", "2026-01-04T00:00:01Z", base, pass_xml, ci="passed", commit="1" * 40, scope_ctx=at_ctx)
    rec("t1-b", "2026-01-04T00:00:01Z", shrank_zero_gain, pass_xml, ci="passed", commit="2" * 40, scope_ctx=at_ctx)
    rec("t2-after", "2026-01-04T00:00:02Z", shrank_zero_gain, pass_xml, ci="passed", commit="3" * 40, scope_ctx=at_ctx)
    after_tie = cli("trend", "--db", db, *at_ctx)

    # Separate scope: all-zero failures/errors (test scale copy check)
    zf_ctx = ["--project", "demo-service", "--branch", "main", "--scope", "zero-failures"]
    rec("z1-ok", "2026-01-05T00:00:01Z", base, pass_xml, ci="passed", commit="4" * 40, scope_ctx=zf_ctx)
    zero_failures = cli("trend", "--db", db, *zf_ctx)

    # Bounded 1,000-row export generated via real CLI schema + validated by CLI trend
    big_db = td / "big.sqlite"
    big_ctx = ["--project", "demo-big", "--branch", "main", "--scope", "unit-1000"]
    cli("init", "--db", big_db)
    rec("seed-obs", "2026-02-01T00:00:00Z", base, pass_xml, ci="passed", commit="f" * 40, scope_ctx=big_ctx)
    rec("seed-gap", "2026-02-01T00:01:00Z", complete=False, ci="unknown", commit="f" * 40, scope_ctx=big_ctx)
    seed_con = sqlite3.connect(db)
    _, _, _, _, _, _, _, _, _, obs_cov, obs_tests = seed_con.execute(
        "SELECT * FROM runs WHERE run_id='seed-obs'"
    ).fetchone()
    _, _, _, _, _, _, _, _, _, gap_cov, gap_tests = seed_con.execute(
        "SELECT * FROM runs WHERE run_id='seed-gap'"
    ).fetchone()
    seed_con.close()
    con = sqlite3.connect(big_db)
    con.execute("DELETE FROM runs")
    rows_sql = []
    for i in range(1000):
        day = 1 + (i // 1440)
        hr = (i // 60) % 24
        mn = i % 60
        ts = f"2026-02-{day:02d}T{hr:02d}:{mn:02d}:00Z"
        is_gap = (i % 250 == 50)
        rows_sql.append((
            "demo-big", "main", "unit-1000", f"run-{i:04d}", "f" * 40, ts,
            "unknown" if is_gap else "passed", 0 if is_gap else 1, 0,
            gap_cov if is_gap else obs_cov,
            gap_tests if is_gap else obs_tests,
        ))
    con.executemany(
        "INSERT INTO runs VALUES (?,?,?,?,?,?,?,?,?,?,?)",
        rows_sql,
    )
    con.commit()
    con.close()
    thousand = cli("trend", "--db", big_db, *big_ctx)
    assert len(thousand["rows"]) == 1000, len(thousand["rows"])

    # Long unbreakable identifiers (128 chars) + SHA-256 commit for 320px wrap check
    long_id = "r" * 128
    long_ctx = ["--project", "p" * 128, "--branch", "b" * 128, "--scope", "s" * 128]
    rec(long_id, "2026-01-06T00:00:01Z", base, pass_xml, ci="passed", commit="9" * 64, scope_ctx=long_ctx)
    long_export = cli("trend", "--db", db, *long_ctx)

    return {
        "mixed": mixed,
        "empty": empty,
        "baseline_resp": baseline_resp,
        "shrink_pos": shrink_pos,
        "file_count": file_count,
        "after_tie": after_tie,
        "zero_failures": zero_failures,
        "thousand": thousand,
        "long_export": long_export,
    }


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--out-dir", type=Path, help="output directory (default: fresh system temporary directory)")
    parser.add_argument("--prefix", default="audit")
    parser.add_argument("--executable", default=os.getenv("COVERWHY_CHROME"))
    args = parser.parse_args()
    if args.out_dir is None:
        args.out_dir = Path(tempfile.mkdtemp(prefix="coverwhy-history-audit-"))
    args.out_dir.mkdir(parents=True, exist_ok=True)

    receipt: list[dict[str, Any]] = []
    failures: list[str] = []

    def check(case_id: str, area: str, desc: str, fn) -> None:
        t0 = time.monotonic()
        try:
            detail = fn() or "ok"
            receipt.append({"id": case_id, "area": area, "description": desc, "status": "PASS", "ms": round((time.monotonic() - t0) * 1000), "detail": detail})
            print(f"PASS [{case_id}] {desc} ({detail})")
        except Exception as exc:
            receipt.append({"id": case_id, "area": area, "description": desc, "status": "FAIL", "ms": round((time.monotonic() - t0) * 1000), "detail": str(exc)})
            failures.append(f"{case_id}: {exc}")
            print(f"FAIL [{case_id}] {desc}: {exc}")

    with tempfile.TemporaryDirectory() as td:
        exports = build_history_exports(Path(td))
        with sync_playwright() as p:
            browser = p.chromium.launch(headless=True, executable_path=args.executable, args=["--no-sandbox"])

            # ================= HISTORY AUDIT =================
            hpage = browser.new_page(viewport={"width": 1280, "height": 900})
            hpage.set_default_timeout(5000)
            herrors: list[str] = []
            hreqs: list[str] = []
            hpage.on("pageerror", lambda e: herrors.append(str(e)))
            hpage.on("console", lambda m: herrors.append(m.text) if m.type == "error" else None)
            hpage.on("request", lambda r: hreqs.append(r.url) if r.url.startswith(("http:", "https:", "ws:", "wss:")) else None)
            hpage.add_init_script("""(() => {
              const orig = File.prototype.arrayBuffer;
              const origText = File.prototype.text;
              File.prototype.arrayBuffer = function() {
                if (this.name === 'slow-history.json') {
                  return new Promise(res => setTimeout(res, 180)).then(() => orig.call(this));
                }
                return orig.call(this);
              };
              File.prototype.text = function() {
                if (this.name === 'slow-history.json') {
                  return new Promise(res => setTimeout(res, 180)).then(() => origText.call(this));
                }
                return origText.call(this);
              };
            })();""")
            hpage.goto((ROOT / "docs/history.html").as_uri())

            def h_load(data: dict[str, Any], name: str = "history.json") -> None:
                hpage.locator("#file").set_input_files(make_file(name, data))
                expect(hpage.locator("#status")).to_contain_text("Loaded")

            check("H01", "history", "First-visit CSP, labels, empty state, zero network", lambda: (
                assert_all([
                    ("connect-src 'none'" in (hpage.locator('meta[http-equiv="Content-Security-Policy"]').get_attribute("content") or ""), "missing connect-src none"),
                    (hpage.locator("#file").evaluate("e => e.labels.length") == 1, "file input label count != 1"),
                    (hpage.locator("#view").is_hidden(), "view should be hidden initially"),
                    (hpage.locator("#clear").is_disabled(), "clear should be disabled initially"),
                ]),
                hpage.screenshot(path=str(args.out_dir / f"{args.prefix}_history_empty_1280.png"), full_page=True),
                "csp+aria ok",
            )[-1])

            check("H02", "history", "Export-wide uncertainty summary visible on default landing page (page 2)", lambda: (
                h_load(exports["mixed"]),
                hpage.screenshot(path=str(args.out_dir / f"{args.prefix}_history_mixed_1280.png"), full_page=True),
                assert_text_contains(hpage.locator("#evidence-summary"), "missing-report gap"),
                assert_text_contains(hpage.locator("#evidence-summary"), "incomplete"),
                assert_text_contains(hpage.locator("#evidence-summary"), "unattested"),
                assert_text_contains(hpage.locator("#evidence-summary"), "ambiguous"),
                assert_text_contains(hpage.locator("#evidence-summary"), "format change"),
                assert_text_contains(hpage.locator("#evidence-summary"), "repeated identical"),
                "page-2 summary retains all earlier uncertainty",
            )[-1])

            check("H03", "history", "CLI data.limits rendered in history view", lambda: (
                assert_text_contains(hpage.locator("#export-limits"), "caller assertions"),
                "CLI limits visible",
            )[-1])

            check("H04", "history", "Repeated identical aggregate runs explicitly labeled", lambda: (
                assert_text_contains(
                    hpage.locator("#runs article").filter(has=hpage.get_by_role("heading", name="25-run", exact=True)),
                    "Repeated identical aggregate",
                ),
                hpage.locator("#older").click(),
                assert_text_contains(
                    hpage.locator("#runs article").filter(has=hpage.get_by_role("heading", name="07-go-repeat", exact=True)),
                    "Repeated identical aggregate",
                ),
                hpage.locator("#newer").click(),
                "repeated runs flagged without hiding deltas",
            )[-1])

            check("H05", "history", "Denominator shrink with positive covered gain flagged", lambda: (
                h_load(exports["shrink_pos"]),
                assert_text_contains(hpage.locator("#latest-change"), "measured units fell"),
                "4/10 -> 5/6 warned",
            )[-1])

            check("H06", "history", "File-count change flagged even when denominator did not shrink", lambda: (
                h_load(exports["file_count"]),
                assert_text_contains(hpage.locator("#latest-change"), "file count changed"),
                "2 -> 3 files warned",
            )[-1])

            check("H07", "history", "Latest run after earlier timestamp tie surfaces blocked delta in summary", lambda: (
                h_load(exports["after_tie"]),
                assert_text_contains(hpage.locator("#latest-change"), "ambiguous"),
                "blocked adjacent comparison surfaced in section 2",
            )[-1])

            check("H08", "history", "Zero failures/errors export avoids confusing 'scale: 0–0' copy", lambda: (
                h_load(exports["zero_failures"]),
                assert_text_not_contains(hpage.locator("#runs"), "0–0"),
                assert_text_contains(hpage.locator("#runs"), "No failures or errors observed"),
                "clear zero-failure copy",
            )[-1])

            check("H09", "history", "Wrong file type, empty file, invalid UTF-8, baseline response rejected cleanly", lambda: (
                h_load(exports["mixed"]),
                hpage.locator("#file").set_input_files(make_file("empty.json", b"")),
                assert_text_contains(hpage.locator("#status"), "empty"),
                assert_all([(hpage.locator("#view").is_hidden(), "empty must clear view")]),
                h_load(exports["mixed"]),
                hpage.locator("#file").set_input_files(make_file("bad-utf8.json", b"\xff\xfe")),
                assert_text_contains(hpage.locator("#status"), "UTF-8"),
                assert_all([(hpage.locator("#view").is_hidden(), "bad-utf8 must clear view")]),
                h_load(exports["mixed"]),
                hpage.locator("#file").set_input_files(make_file("baseline.json", exports["baseline_resp"])),
                assert_text_contains(hpage.locator("#status"), "Could not read"),
                h_load(exports["mixed"]),
                hpage.locator("#file").set_input_files(make_file("notes.txt", b"not json", mime="text/plain")),
                assert_text_contains(hpage.locator("#status"), "Could not read"),
                "all invalid inputs cleared previous view",
            )[-1])

            check("H10", "history", "Rapid upload replacement prevents stale slow read from overwriting newer export", lambda: (
                hpage.locator("#file").set_input_files(make_file("slow-history.json", exports["zero_failures"])),
                hpage.locator("#file").set_input_files(make_file("fast-history.json", exports["file_count"])),
                expect(hpage.locator("#status")).to_contain_text("Loaded 2 observations"),
                hpage.wait_for_timeout(250),
                assert_text_contains(hpage.locator("#context"), "file-count-change"),
                "fast read won over stale slow read",
            )[-1])

            check("H11", "history", "Large bounded 1,000-row CLI export loads cleanly & paginates", lambda: (
                (lambda t0: (
                    h_load(exports["thousand"]),
                    expect(hpage.locator("#range")).to_contain_text("Rows 981–1000 of 1000"),
                    assert_text_contains(hpage.locator("#evidence-summary"), "missing-report gap"),
                    hpage.locator("#older").click(),
                    expect(hpage.locator("#range")).to_contain_text("Rows 961–980 of 1000"),
                    f"1000 rows loaded in {round((time.monotonic()-t0)*1000)}ms",
                )[-1])(time.monotonic()),
            )[-1])

            def check_history_viewports() -> str:
                h_load(exports["long_export"])
                for wpx in (320, 390, 1280):
                    hpage.set_viewport_size({"width": wpx, "height": 844})
                    sw = hpage.evaluate("document.documentElement.scrollWidth")
                    iw = hpage.evaluate("window.innerWidth")
                    assert sw <= iw, f"history overflow at {wpx}px: scrollWidth={sw} > innerWidth={iw}"
                    low = hpage.evaluate(CONTRAST_JS)
                    assert not low, f"history low contrast at {wpx}px: {low}"
                h_load(exports["mixed"])
                for wpx in (320, 390, 1280):
                    hpage.set_viewport_size({"width": wpx, "height": 844})
                    sw = hpage.evaluate("document.documentElement.scrollWidth")
                    iw = hpage.evaluate("window.innerWidth")
                    assert sw <= iw, f"history mixed overflow at {wpx}px: scrollWidth={sw} > innerWidth={iw}"
                    low = hpage.evaluate(CONTRAST_JS)
                    assert not low, f"history mixed low contrast at {wpx}px: {low}"
                    if wpx == 320:
                        hpage.screenshot(path=str(args.out_dir / f"{args.prefix}_history_mixed_320.png"), full_page=True)
                    elif wpx == 390:
                        hpage.screenshot(path=str(args.out_dir / f"{args.prefix}_history_mixed_390.png"), full_page=True)
                return "320/390/1280 zero overflow & AA contrast"

            check("H12", "history", "Long 128-char IDs & mixed export at 320/390/1280px (no overflow, AA contrast)", check_history_viewports)
            check("H13", "history", "Empty export state clearly says no observations", lambda: (
                h_load(exports["empty"]),
                assert_text_contains(hpage.locator("#context"), "no observations"),
                assert_all([(hpage.locator("#runs article").count() == 0, "empty export must render 0 cards")]),
                assert_all([(not hpage.locator("#evidence-summary").is_visible(), "empty export hides uncertainty summary")]),
                "empty state clean",
            )[-1])
            check("H14", "history", "Zero external requests, zero console/page errors, zero web storage", lambda: (
                assert_all([
                    (not hreqs, f"external requests: {hreqs}"),
                    (not herrors, f"console/page errors: {herrors}"),
                    (hpage.evaluate("localStorage.length === 0 && sessionStorage.length === 0"), "storage not empty"),
                ]),
                "offline+clean",
            )[-1])
            hpage.close()

            # ================= WORKBENCH AUDIT =================
            wpage = browser.new_page(viewport={"width": 1280, "height": 900}, accept_downloads=True)
            wpage.set_default_timeout(5000)
            werrors: list[str] = []
            wreqs: list[str] = []
            wpage.on("pageerror", lambda e: werrors.append(str(e)))
            wpage.on("console", lambda m: werrors.append(m.text) if m.type == "error" else None)
            wpage.on("request", lambda r: wreqs.append(r.url) if r.url.startswith(("http:", "https:", "ws:", "wss:")) else None)
            wpage.goto((ROOT / "docs/product-diagnostics-workbench.html").as_uri())

            check("W01", "workbench", "First-visit CSP, role=group drop zones, clear available vs experimental vs unsupported", lambda: (
                assert_all([
                    ("connect-src 'none'" in (wpage.locator('meta[http-equiv="Content-Security-Policy"]').get_attribute("content") or ""), "missing connect-src none"),
                    (wpage.locator("#a-drop").get_attribute("role") == "group", "a-drop missing role=group"),
                    (wpage.locator("#b-drop").get_attribute("role") == "group", "b-drop missing role=group"),
                    (wpage.locator("#support-matrix").is_visible(), "support-matrix not visible on first visit"),
                ]),
                assert_text_contains(wpage.locator("#support-matrix"), "Available here"),
                assert_text_contains(wpage.locator("#support-matrix"), "Experimental opt-in"),
                assert_text_contains(wpage.locator("#support-matrix"), "Not supported here"),
                wpage.screenshot(path=str(args.out_dir / f"{args.prefix}_workbench_empty_1280.png"), full_page=True),
                "csp+aria+capability matrix visible",
            )[-1])

            check("W02", "workbench", "Empty controls disabled (clear, attested, export-select, prepare-export)", lambda: (
                assert_all([
                    (wpage.locator("#a-clear").is_disabled(), "a-clear should be disabled when empty"),
                    (wpage.locator("#b-clear").is_disabled(), "b-clear should be disabled when empty"),
                    (wpage.locator("#attested").is_disabled(), "attested should be disabled when empty"),
                    (wpage.locator("#export-select").is_disabled(), "export-select should be disabled when empty"),
                    (wpage.locator("#prepare-export").is_disabled(), "prepare-export should be disabled when empty"),
                ]),
                "all non-applicable controls disabled",
            )[-1])

            check("W03", "workbench", "Sample buttons expose aria-pressed and clear on incompatible/clear", lambda: (
                wpage.click("#sample-config"),
                assert_all([
                    (wpage.locator("#sample-config").get_attribute("aria-pressed") == "true", "sample-config aria-pressed!=true"),
                    (wpage.locator("#sample-pair").get_attribute("aria-pressed") == "false", "sample-pair aria-pressed!=false"),
                    (not wpage.locator("#a-clear").is_disabled(), "a-clear must be enabled when loaded"),
                    (wpage.locator("#b-clear").is_disabled(), "b-clear must stay disabled when empty"),
                    (wpage.locator("#attested").is_disabled(), "attested must be disabled for config-only"),
                    (not wpage.locator("#export-select").is_disabled(), "export-select must be enabled when loaded"),
                ]),
                wpage.click("#a-clear"),
                assert_all([
                    (wpage.locator("#sample-config").get_attribute("aria-pressed") == "false", "aria-pressed not reset on clear"),
                    (wpage.locator("#a-clear").is_disabled(), "a-clear should disable after clear"),
                ]),
                "aria-pressed + contextual enable/disable ok",
            )[-1])

            check("W04", "workbench", "Error state keeps Clear enabled so keyboard users can dismiss error", lambda: (
                wpage.locator("#a-file").set_input_files(make_file("empty.json", b"")),
                assert_text_contains(wpage.locator("#a-status.error"), "empty"),
                assert_all([(not wpage.locator("#a-clear").is_disabled(), "a-clear should be enabled to dismiss error")]),
                wpage.click("#a-clear"),
                assert_text_contains(wpage.locator("#a-status"), "No report selected."),
                assert_all([(wpage.locator("#a-clear").is_disabled(), "a-clear disabled after dismissing error")]),
                "error dismiss lifecycle ok",
            )[-1])

            check("W05", "workbench", "Incomplete CI capture disables attested checkbox and blocks comparison", lambda: (
                wpage.click("#sample-single"),
                (lambda partial: (
                    partial["signals"].update(uninspected_lines=1, unmatched_lines=0),
                    partial["signals"].update(limited=True),
                    wpage.locator("#b-file").set_input_files(make_file("partial.json", partial)),
                    expect(wpage.locator("#b-status")).to_contain_text("Incomplete marker evidence"),
                    assert_all([(wpage.locator("#attested").is_disabled(), "attested must be disabled when partial")]),
                    assert_text_contains(wpage.locator("#compare-status"), "withheld"),
                ))(wpage.evaluate("() => JSON.parse(JSON.stringify(CW_WORKBENCH_SAMPLES.first))")),
                "partial capture abstention + disabled checkbox",
            )[-1])

            def check_workbench_export() -> str:
                wpage.click("#sample-pr")
                wpage.select_option("#export-select", "a")
                wpage.click("#prepare-export")
                pv = wpage.locator("#preview").input_value()
                for needle in ("advisory only", "missing", "Limit:"):
                    assert needle.lower() in pv.lower(), f"missing {needle!r} in preview"
                with wpage.expect_download() as dl_info:
                    wpage.click("#download")
                dl_text = dl_info.value.path().read_text(encoding="utf-8").replace("\r\n", "\n")
                assert dl_text == pv, "downloaded text differs from reviewed preview"
                return "preview & download retain status/missing/limits"

            check("W06", "workbench", "Uncertainty survives local preview & download export", check_workbench_export)

            check("W07", "workbench", "dragleave over child element does not flicker-remove .drag highlight", lambda: (
                wpage.evaluate("""() => {
                  const drop = document.getElementById('a-drop');
                  const child = document.getElementById('a-file');
                  drop.classList.add('drag');
                  drop.dispatchEvent(new DragEvent('dragleave', {relatedTarget: child, bubbles: true}));
                }"""),
                assert_all([(wpage.evaluate("() => document.getElementById('a-drop').classList.contains('drag')"), "drag class dropped on child relatedTarget")]),
                wpage.evaluate("""() => {
                  const drop = document.getElementById('a-drop');
                  drop.dispatchEvent(new DragEvent('dragleave', {relatedTarget: document.body, bubbles: true}));
                }"""),
                assert_all([(not wpage.evaluate("() => document.getElementById('a-drop').classList.contains('drag')"), "drag class not removed on outside relatedTarget")]),
                "dragleave relatedTarget handled cleanly",
            )[-1])

            def check_workbench_viewports() -> str:
                wpage.click("#sample-pair")
                wpage.check("#attested")
                for wpx in (320, 390, 1280):
                    wpage.set_viewport_size({"width": wpx, "height": 844})
                    sw = wpage.evaluate("document.documentElement.scrollWidth")
                    iw = wpage.evaluate("window.innerWidth")
                    assert sw <= iw, f"workbench overflow at {wpx}px: scrollWidth={sw} > innerWidth={iw}"
                    low = wpage.evaluate(CONTRAST_JS)
                    assert not low, f"workbench low contrast at {wpx}px: {low}"
                    if wpx == 320:
                        wpage.screenshot(path=str(args.out_dir / f"{args.prefix}_workbench_pair_320.png"), full_page=True)
                    elif wpx == 390:
                        wpage.screenshot(path=str(args.out_dir / f"{args.prefix}_workbench_pair_390.png"), full_page=True)
                    elif wpx == 1280:
                        wpage.screenshot(path=str(args.out_dir / f"{args.prefix}_workbench_pair_1280.png"), full_page=True)
                return "320/390/1280 zero overflow & AA contrast"

            check("W08", "workbench", "Pair comparison at 320/390/1280px (no overflow, AA contrast)", check_workbench_viewports)
            check("W09", "workbench", "Zero external requests, zero console/page errors, zero web storage", lambda: (
                assert_all([
                    (not wreqs, f"external requests: {wreqs}"),
                    (not werrors, f"console/page errors: {werrors}"),
                    (wpage.evaluate("localStorage.length === 0 && sessionStorage.length === 0"), "storage not empty"),
                ]),
                "offline+clean",
            )[-1])
            wpage.close()
            browser.close()

    receipt_path = args.out_dir / f"{args.prefix}_receipt.json"
    receipt_path.write_text(json.dumps({"prefix": args.prefix, "total": len(receipt), "passed": len(receipt) - len(failures), "failed": len(failures), "cases": receipt}, indent=2), encoding="utf-8")
    print(f"\nSUMMARY: {len(receipt) - len(failures)}/{len(receipt)} passed -> {receipt_path}")
    return 1 if failures else 0


def assert_all(pairs: list[tuple[bool, str]]) -> None:
    for ok, msg in pairs:
        assert ok, msg


def assert_text_contains(locator, needle: str) -> None:
    expect(locator).to_contain_text(needle, ignore_case=True)


def assert_text_not_contains(locator, needle: str) -> None:
    expect(locator).not_to_contain_text(needle, ignore_case=True)


if __name__ == "__main__":
    raise SystemExit(main())
