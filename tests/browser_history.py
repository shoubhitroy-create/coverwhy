"""Offline aggregate history dashboard exercised with actual candidate CLI exports.

Creates only synthetic reports and a disposable local SQLite database.
Requires Playwright with existing Chromium; no server or external resources.
"""
import copy
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile

from playwright.sync_api import expect, sync_playwright


ROOT = Path(__file__).resolve().parents[1]


def file(name, data):
    payload = data if isinstance(data, bytes) else json.dumps(data).encode()
    return {"name": name, "mimeType": "application/json", "buffer": payload}


with tempfile.TemporaryDirectory() as temp:
    temp = Path(temp)
    db = temp / "history.sqlite"
    context = ["--project", "demo", "--branch", "main", "--scope", "unit-linux"]

    def cli(*args):
        proc = subprocess.run([sys.executable, "-B", str(ROOT / "coverwhy_history.py"), *map(str,args)],
                              capture_output=True, text=True, check=False, timeout=25)
        assert proc.returncode == 0, proc.stderr
        return json.loads(proc.stdout)

    def write(name, content):
        p = temp/name; p.write_text(content, encoding="utf-8"); return p

    base = write("base.info", "TN:\nSF:x.py\nDA:1,1\nDA:2,0\nLF:2\nLH:1\nend_of_record\n")
    head = write("head.info", "TN:\nSF:x.py\nDA:1,1\nLF:1\nLH:1\nend_of_record\n")
    warn = write("warning.info", "TN:\nSF:x.py\nDA:1,1\nLF:1\nLH:0\nend_of_record\n")
    go = write("cover.out", "mode: set\nx.go:1.1,1.3 12 1\n")
    pass_tests = write("pass.xml", '<testsuite name="s" tests="3"><testcase classname="C" name="a"/><testcase classname="C" name="b"/><testcase classname="C" name="c"><skipped/></testcase></testsuite>')
    fail_tests = write("fail.xml", '<testsuite name="s" tests="3"><testcase classname="C" name="a"><failure message="no raw data"/></testcase><testcase classname="C" name="b"><error message="again"/></testcase><testcase classname="C" name="c"/></testsuite>')
    incomplete_tests = write("partial.xml", '<testsuite name="s" tests="5"><testcase classname="C" name="a"/></testsuite>')
    cli("init", "--db", db)

    def stamp(i):
        return f"2026-01-01T00:00:{i:02d}Z"

    def record(run, time, cov=None, tests=None, complete=True, ref=False):
        args = ["record", "--db", db, *context, "--run-id", run, "--commit", "a"*40,
                "--observed-at",stamp(time),"--ci-state","passed" if ref else "failed"]
        if cov is not None: args += ["--coverage",cov]
        if tests is not None: args += ["--tests",tests]
        if cov is None and tests is None: args += ["--no-reports"]
        if complete: args += ["--complete"]
        if ref: args += ["--reference"]
        return cli(*args)

    def trend(*args):
        return cli("trend","--db",db,*context,*args)

    record("01-base",1,base,pass_tests,ref=True)
    record("02-scope-shrank",2,head,fail_tests)
    record("03-gap",3,complete=False)
    record("04-incomplete",4,warn,incomplete_tests)
    record("05-unattested",5,head,pass_tests,complete=False)
    record("06-go",6,go,pass_tests)
    record("07-go",7,go,pass_tests)
    record("08-format",8,head,pass_tests)
    record("09-tied-a",9,head,pass_tests)
    record("09-tied-b",9,base,pass_tests)
    record("10-after-tie",10,base,pass_tests)
    record("11-unique",11,head,pass_tests)

    two = trend("--until",stamp(3))
    small = trend()
    tie = trend("--until",stamp(10),"--limit",1)
    empty = trend("--until",stamp(1))
    assert two["rows"][1]["deltas"]["coverage"]["coverage_fraction_direction"]=="up"
    assert tie["truncated"] and tie["rows"][0]["deltas"]["coverage"]["status"]=="ambiguous_time"
    for i in range(12,27):
        record(f"{i:02d}-run",i,head,pass_tests)
    large = trend()

    # Actual CLI exports for exact signed half-ties, not hand-built JSON.
    # Go weighted counts make tiny fixtures even at large denominators.
    rounding_cases = []
    for i, (ac, am, bc, bm, pp, direction) in enumerate((
        (1, 7680, 8, 234375, "-0.009608", "down"),
        (8, 234375, 1, 7680, "0.009608", "up"),
        (59999998, 600000000, 60000001, 600000000, "0.000000", "up"),
        (60000001, 600000000, 59999998, 600000000, "0.000000", "down"),
    )):
        ctx = ["--project", "demo", "--branch", "main", "--scope", f"rounding-{i}"]
        for run, time, covered, measured in (("tie-before", 1, ac, am), ("tie-after", 2, bc, bm)):
            report = write(run+".out", f"mode: set\nx.go:1.1,1.3 {covered} 1\n"
                           f"x.go:2.1,2.3 {measured-covered} 0\n")
            cli("record", "--db", db, *ctx, "--run-id", run, "--commit", "a"*40,
                "--observed-at", stamp(time), "--coverage", report, "--format", "go", "--complete")
        export = cli("trend", "--db", db, *ctx)
        d = export["rows"][1]["deltas"]["coverage"]
        assert d["percentage_points_display"]==pp and d["coverage_fraction_direction"]==direction
        rounding_cases.append((export, pp, direction))

with sync_playwright() as w:
    exe=os.getenv("COVERWHY_CHROME")
    browser=w.chromium.launch(**({"executable_path":exe} if exe else {"channel":"chrome"}))
    page=browser.new_page(viewport={"width":360,"height":780})
    page.set_default_timeout(5000)
    errors=[]; network=[]
    page.on("pageerror",lambda e: errors.append(str(e)))
    page.on("request",lambda r: network.append(r.url) if r.url.startswith(("http:","https:")) else None)
    page.goto((ROOT/"docs/history.html").as_uri())

    def load(data):
        page.locator("#file").set_input_files(file("history.json",data))
        expect(page.locator("#status")).to_contain_text("Loaded")

    def reject(data):
        page.locator("#file").set_input_files(file("bad.json",data))
        expect(page.locator("#status")).to_contain_text("Could not read")
        expect(page.locator("#view")).to_be_hidden()
        assert page.locator("#runs article").count()==0

    def card(run):
        return page.locator("#runs article").filter(has=page.get_by_role("heading",name=run,exact=True))

    # Exact source CLI export: denominator warning, separate metrics, native
    # keyboard metadata, no browser storage or network.
    load(two)
    expect(page.locator("#latest")).to_contain_text("100.000000%")
    expect(page.locator("#latest")).to_contain_text("1 / 1 reported lines")
    expect(page.locator("#latest")).to_contain_text("1 failure · 1 error")
    expect(page.locator("#latest-change")).to_contain_text("not evidence of more covered code")
    expect(card("02-scope-shrank")).to_contain_text("covered 0; measured -1; files 0")
    expect(card("01-base")).to_contain_text("Count scale: 0–2 reported lines")
    expect(card("02-scope-shrank")).to_contain_text("Count scale: 0–2 reported lines")
    detail=card("02-scope-shrank").locator("details")
    detail.locator("summary").focus();detail.locator("summary").press("Enter")
    assert detail.evaluate("d=>d.open")
    expect(detail).to_contain_text("Commit (caller supplied)")
    assert page.evaluate("document.documentElement.scrollWidth")==360
    assert page.evaluate("localStorage.length===0 && sessionStorage.length===0")
    print("PASS real CLI: percentage/count split and denominator warning; keyboard and 360px layout")

    load(small)
    gap=card("03-gap")
    expect(gap).to_contain_text("No coverage report recorded")
    expect(gap).to_contain_text("No test report recorded")
    assert gap.locator(".track").count()==0
    partial=card("04-incomplete")
    expect(partial).to_contain_text("Partial parsed counts")
    expect(partial).to_contain_text("No percentage or delta asserted")
    assert partial.locator(".track").count()==0
    expect(card("05-unattested")).to_contain_text("intended scope not attested")
    expect(card("06-go")).to_contain_text("Intended collection completeness not attested")
    expect(card("06-go")).to_contain_text("Count scale: 0–12 weighted statements")
    expect(card("08-format")).to_contain_text("Different coverage report formats; counts not compared")
    expect(card("09-tied-a")).to_contain_text("Timestamp order ambiguous")
    expect(card("09-tied-b")).to_contain_text("Timestamp order ambiguous")
    expect(card("10-after-tie")).to_contain_text("Timestamp order ambiguous")
    expect(card("11-unique")).to_contain_text("Coverage fraction up")
    print("PASS report gaps, incomplete evidence, unattested scope, different units and timestamp ambiguity")

    load(tie)
    expect(page.locator("#truncated")).to_be_visible()
    expect(page.locator("#latest")).to_contain_text("Ambiguous order")
    expect(page.locator("#latest")).not_to_contain_text("100.000000%")
    expect(page.locator("#runs")).to_contain_text("Timestamp order ambiguous")
    load(empty)
    expect(page.locator("#context")).to_contain_text("no observations")
    assert page.locator("#runs article").count()==0
    print("PASS truncated timestamp boundary and empty export")

    # The browser and CLI must agree on ties-to-even in both directions,
    # including a rounded zero whose exact fraction direction is still nonzero.
    for export, pp, direction in rounding_cases:
        load(export)
        display = "+"+pp if float(pp)>0 else pp
        expect(card("tie-after")).to_contain_text(
            f"Coverage fraction {direction} ({display} percentage points, rounded)")
        expect(page.locator("#context")).to_contain_text("2 listed runs")
    # The previous double-rounding defect produced -0.009607 on the first
    # fixture; a mismatched/tampered export must remain rejected, not silently
    # normalized by the browser.
    incorrect = copy.deepcopy(rounding_cases[0][0])
    incorrect["rows"][1]["deltas"]["coverage"]["percentage_points_display"] = "-0.009607"
    reject(incorrect)
    print("PASS real CLI/browser positive and negative half-ties, signed direction at rounded zero, inconsistent old delta rejected")

    load(large)
    expect(page.locator("#range")).to_contain_text("Rows 21–27 of 27")
    assert page.locator("#runs article").count()==7
    page.locator("#older").focus();page.locator("#older").press("Enter")
    expect(page.locator("#range")).to_contain_text("Rows 1–20 of 27")
    assert page.locator("#runs article").count()==20
    expect(page.locator("#runs-title")).to_be_focused()
    page.locator("#newer").focus();page.locator("#newer").press("Enter")
    expect(page.locator("#range")).to_contain_text("Rows 21–27 of 27")
    expect(page.locator("#runs-title")).to_be_focused()
    assert page.evaluate("document.documentElement.scrollWidth")==360
    print("PASS bounded chronological pagination and keyboard focus")

    # Rejection clears old results: wrong schema, private or markup-like
    # fields, unsafe integer, false percentage, inconsistent delta or order.
    mutations=[
        lambda x:x.update(schema="coverwhy-local-history-v2"),
        lambda x:x.update(status="reference_observation"),
        lambda x:x["rows"][0].update(run_id="<img src=https://example.com/a>"),
        lambda x:x["rows"][0].update(flag="unrecognized"),
        lambda x:x["rows"][0]["coverage"].update(measured=10**16),
        lambda x:x["rows"][1]["coverage"].update(percentage_display="99.000000"),
        lambda x:x["rows"][1]["deltas"]["coverage"].update(covered=10),
        lambda x:x["rows"][1].update(observed_at="2026-02-30T00:00:00Z"),
        lambda x:x["rows"][1].update(scope="different-scope"),
        lambda x:x["rows"][0]["tests"].update(records=9),
        lambda x:x["rows"].reverse(),
    ]
    for mutate in mutations:
        load(two)
        bad=copy.deepcopy(two);mutate(bad);reject(bad)
        expect(page.locator("#status")).not_to_contain_text("https://example.com")
    reject(b"{broken")
    load(two)
    page.locator("#file").set_input_files(file("oversized.json",b" "*(8*1024*1024+1)))
    expect(page.locator("#status")).to_contain_text("too large")
    expect(page.locator("#view")).to_be_hidden()
    load(two)
    page.locator("#clear").focus();page.locator("#clear").press("Enter")
    expect(page.locator("#view")).to_be_hidden()
    expect(page.locator("#file")).to_be_focused()
    assert page.locator("#runs article").count()==0
    assert page.evaluate("document.querySelector('#file').files.length===0")
    print("PASS malformed/incompatible/inconsistent/oversized imports and clear")

    # Desktop visual evidence, synthetic fixtures only.
    page.set_viewport_size({"width":1180,"height":900})
    load(two)
    assert page.evaluate("document.documentElement.scrollWidth")==1180
    screenshot=os.getenv("COVERWHY_HISTORY_SCREENSHOT")
    if screenshot: page.screenshot(path=screenshot,full_page=True)
    assert not errors,errors
    assert not network,network
    assert page.evaluate("localStorage.length===0 && sessionStorage.length===0")
    browser.close()
    print("PASS desktop view, zero HTTP(S) requests, no page errors or browser storage")
