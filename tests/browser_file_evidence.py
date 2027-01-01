"""Browser smoke tests for private, report-relative file evidence.

All inputs are tiny synthetic fixtures. No external endpoint or project source
is required. The report JSON is unchanged by the browser-only drilldown.
"""
import json
import os
from pathlib import Path

from playwright.sync_api import expect, sync_playwright


def file(name, text):
    return {"name": name, "mimeType": "application/octet-stream", "buffer": text.encode()}


def lcov(*sections):
    return "".join(f"SF:{name}\n" + "".join(f"DA:{ln},{hits}\n" for ln, hits in data)
                   + "end_of_record\n" for name, data in sections)


with sync_playwright() as w:
    executable = os.getenv("COVERWHY_CHROME")
    launch = {"executable_path": executable} if executable else {"channel": "chrome"}
    browser = w.chromium.launch(**launch)
    page = browser.new_page(viewport={"width": 360, "height": 780})
    page.set_default_timeout(5000)
    errors, external = [], []
    page.on("pageerror", lambda e: errors.append(str(e)))
    page.on("request", lambda r: external.append(r.url) if r.url.startswith(("http:", "https:")) else None)
    page.goto(Path("docs/index.html").resolve().as_uri() + "#coverage")

    def showFiles():
        page.locator("#files").evaluate("d => d.open = true")

    def row(path):
        return page.locator("#list .file").filter(has=page.locator("code").get_by_text(path, exact=True))

    def openEvidence(path, keyboard=False):
        detail = row(path).locator(".file-evidence")
        if not detail.evaluate("d => d.open"):
            summary = detail.locator("summary")
            if keyboard:
                summary.focus()
                summary.press("Enter")
            else:
                summary.click()
        expect(detail.locator(".evidence-side").first).to_be_visible()
        return detail

    before = lcov(("app/same.js", [(1, 1), (2, 0)]),
                  ("app/removed.js", [(4, 0)]),
                  ("app/changed.js", [(9, 0), (10, 0)]))
    after = lcov(("app/same.js", [(1, 0), (2, 1)]),
                 ("app/added.js", [(7, 0)]),
                 ("app/changed.js", [(9, 1), (10, 0)]))
    page.locator("#base").set_input_files(file("base.lcov", before))
    page.locator("#head").set_input_files(file("head.lcov", after))
    expect(page.locator("#kind")).to_contain_text("YOUR REPORTS")
    showFiles()
    assert row("app/same.js").count() == 0
    original = page.evaluate("JSON.stringify(state.lastReport)")
    page.locator("#f-all").check()
    expect(row("app/same.js")).to_be_visible()
    expect(row("app/same.js")).to_contain_text("same counts (line identity unknown)")
    detail = openEvidence("app/same.js", keyboard=True)
    sides = detail.locator(".evidence-side")
    expect(sides.nth(0)).to_contain_text("Previous report")
    expect(sides.nth(0)).to_contain_text("1 covered / 2 measured lines")
    expect(sides.nth(0)).to_contain_text("Covered line numbers (1): 1")
    expect(sides.nth(0)).to_contain_text("Missed line numbers (1): 2")
    expect(sides.nth(1)).to_contain_text("Current report")
    expect(sides.nth(1)).to_contain_text("Covered line numbers (1): 2")
    expect(sides.nth(1)).to_contain_text("Missed line numbers (1): 1")
    expect(detail).to_contain_text("No source diff or line identity mapping")
    # Each side needs its own deliberate file selection. Text looking like
    # executable markup remains literal; neither exports nor requests gain it.
    def overlay(card):
        tool = card.locator(".source-overlay")
        tool.locator("summary").click()
        return tool

    local = overlay(sides.nth(0))
    picker = local.locator("input")
    picker.set_input_files(file("different.js", "source"))
    expect(local.get_by_role("status")).to_contain_text("Filename does not match")
    assert not local.locator(".source-log li").count()
    secret = '<img src="https://invalid.example/should-not-load" onerror="window.__unsafe=1">'
    picker.set_input_files(file("same.js", secret + "\r\nreturn false\r\n// unknown\u202e\r\n"))
    expect(local.locator(".source-covered code")).to_have_text(secret)
    expect(local.locator(".source-missed code")).to_have_text("return false")
    expect(local.locator(".source-unknown small")).to_have_text("3 · No record")
    expect(local.locator(".source-unknown code")).to_have_text(r"// unknown\u{202e}")
    expect(local.get_by_role("status")).to_contain_text("Lines 1–3 of 3")
    expect(local.locator("img")).to_have_count(0)
    assert not page.evaluate("window.__unsafe")
    assert sides.nth(1).locator(".source-log").count() == 0
    local.get_by_role("button", name="Next missed line").click()
    expect(local.get_by_role("status")).to_contain_text("Selected missed line 2")
    expect(local).to_contain_text("Revision unverified")
    assert secret not in page.evaluate("buildStaticHtml(state.lastReport)")
    local.get_by_role("button", name="Remove source").click()
    expect(picker).to_be_focused()
    expect(local.locator(".source-log")).to_have_count(0)
    # A report that references nonexistent lines is not silently projected.
    picker.set_input_files(file("same.js", "one line\n"))
    expect(local.get_by_role("status")).to_contain_text("beyond the end")
    expect(local.locator(".source-log")).to_have_count(0)
    picker.set_input_files({"name":"same.js","mimeType":"application/octet-stream","buffer":b"bad\xff\n"})
    expect(local.get_by_role("status")).to_contain_text("UTF-8")
    picker.set_input_files(file("same.js", "a" * (512 * 1024 + 1)))
    expect(local.get_by_role("status")).to_contain_text("512 KiB")
    picker.set_input_files(file("same.js", "x\n" * 20001))
    expect(local.get_by_role("status")).to_contain_text("20,000 lines")
    picker.set_input_files(file("same.js", "text\x00more\n"))
    expect(local.get_by_role("status")).to_contain_text("binary")
    assert page.evaluate("JSON.stringify(state.lastReport)") == original
    with page.expect_download() as download:
        page.locator("#save").click()
    assert json.loads(download.value.path().read_text(encoding="utf-8")) == json.loads(original)

    detail = openEvidence("app/removed.js")
    expect(detail.locator(".evidence-side").nth(0)).to_contain_text("0 covered / 1 measured lines")
    expect(detail.locator(".evidence-side").nth(1)).to_contain_text("Not present in this report")
    detail = openEvidence("app/added.js")
    expect(detail.locator(".evidence-side").nth(0)).to_contain_text("Not present in this report")
    expect(detail.locator(".evidence-side").nth(1)).to_contain_text("0 covered / 1 measured lines")
    assert page.evaluate("document.documentElement.scrollWidth") == 360
    # Controls never conflate evidence display with JSON filters, package rows,
    # or changed-count results.
    page.locator("#f-scope").check()
    assert row("app/same.js").count() == 0
    page.locator("#f-scope").uncheck()
    page.locator("#view-pkg").click()
    expect(page.locator("#lbl-all")).to_be_hidden()
    assert page.locator("#list .file-evidence").count() == 0
    page.locator("#view-file").click()
    page.locator("#f-all").uncheck()

    # Separator normalization updates lookup keys without guessing suffixes.
    page.get_by_text("Options: format, path separators, excluded files", exact=True).click()
    page.locator("#norm").check()
    page.locator("#base").set_input_files(file("base.lcov", lcov(("dir\\a.js", [(1, 0)]))))
    page.locator("#head").set_input_files(file("head.lcov", lcov(("dir/a.js", [(1, 1)]))))
    expect(page.locator("#kind")).to_contain_text("YOUR REPORTS")
    showFiles()
    detail = openEvidence("dir/a.js")
    expect(detail.locator(".evidence-side").nth(0)).to_contain_text("Missed line numbers (1): 1")
    expect(detail.locator(".evidence-side").nth(1)).to_contain_text("Covered line numbers (1): 1")
    page.locator("#clear").click()
    expect(page.locator("#report")).to_be_hidden()
    assert page.locator("#list .file-evidence").count() == 0

    # Modern Python report exposes exclusions separately, never as measured
    # misses. Legacy counts may be precise while line identity is ambiguous.
    def py(version, entry):
        return json.dumps({"meta": {"format": 3, "version": version, "branch_coverage": False},
                           "files": {"example.py": entry}})
    modern = py("7.18.0", {"executed_lines": [1, 4], "missing_lines": [6], "excluded_lines": [9]})
    page.locator("#head").set_input_files(file("coverage.json", modern))
    expect(page.locator("#kind")).to_contain_text("SINGLE PROFILE")
    showFiles()
    detail = openEvidence("example.py")
    expect(detail).to_contain_text("2 covered / 3 measured executable lines")
    expect(detail).to_contain_text("Excluded line numbers (1): 9")
    expect(detail).to_contain_text("Measured but not covered".lower())
    local = overlay(detail.locator(".evidence-side"))
    local.locator("input").set_input_files(file("example.py", "x = 1\n" * 9))
    expect(local.locator(".source-excluded small")).to_have_text("9 · Excluded")
    expect(local.locator(".source-missed small")).to_have_text("6 · Missed")
    # Replaying a long report uses the original full path, never another
    # monorepo file with the same basename, even with normalized separators.
    data = json.loads(modern)
    data["files"] = {
        "b/example.py": {"executed_lines": [99], "missing_lines": [1], "excluded_lines": []},
        "a\\example.py": {"executed_lines": list(range(1, 99)), "missing_lines": [99], "excluded_lines": [100]},
    }
    page.locator("#head").set_input_files(file("long.json", json.dumps(data)))
    expect(page.locator("#kind")).to_contain_text("SINGLE PROFILE")
    page.locator("#norm").check()
    showFiles()
    detail = openEvidence("a/example.py")
    local = overlay(detail.locator(".evidence-side"))
    local.locator("input").set_input_files(file("example.py", "pass\n" * 101))
    local.get_by_role("button", name="Next missed line").click()
    expect(local.get_by_role("status")).to_contain_text("Selected missed line 99")
    expect(local.locator(".source-excluded small")).to_have_text("100 · Excluded")
    expect(local.locator(".source-unknown small")).to_have_text("101 · No record")
    expect(local.locator(".source-covered").last.locator("small")).to_have_text("98 · Covered")
    legacy = py("7.12.0", {"executed_lines": [1, 4], "missing_lines": [6], "excluded_lines": [],
                           "summary": {"covered_lines": 1, "num_statements": 2, "missing_lines": 1, "excluded_lines": 0}})
    page.locator("#head").set_input_files(file("legacy.json", legacy))
    expect(page.locator("#kind")).to_contain_text("SINGLE PROFILE")
    showFiles()
    detail = openEvidence("example.py")
    expect(detail).to_contain_text("potentially ambiguous line identities")
    expect(detail).not_to_contain_text("Covered line numbers")
    expect(detail.locator(".source-overlay")).to_have_count(0)

    # Truncated LCOV data may still be useful observed evidence, but the file
    # warning must survive drilldown. Display is bounded for large files and
    # a new bad input hides stale results.
    incomplete = "SF:incomplete.js\nDA:1,1\nLF:3\nend_of_record\n"
    page.locator("#head").set_input_files(file("incomplete.lcov", incomplete))
    expect(page.locator("#kind")).to_contain_text("SINGLE PROFILE")
    showFiles()
    detail = openEvidence("incomplete.js")
    expect(detail).to_contain_text("Input marked incomplete")
    expect(detail.locator(".source-overlay")).to_have_count(0)
    conflict = "SF:bad.js\nDA:1,1,abc\nend_of_record\nSF:bad.js\nDA:1,0,def\nend_of_record\n"
    page.locator("#head").set_input_files(file("conflict.lcov", conflict))
    expect(page.locator("#kind")).to_contain_text("SINGLE PROFILE")
    showFiles()
    detail = openEvidence("bad.js")
    expect(detail).to_contain_text("No source overlay")
    expect(detail.locator(".source-overlay")).to_have_count(0)
    # Two versions of one path do not describe a single source file. A
    # changed version *between* reports is normal, as are same-version shards.
    def versioned(name, version, count):
        return f"SF:{name}\nVER:{version}\nDA:1,{count}\nend_of_record\n"

    a = versioned("/repo/a.js", "old", 1)
    b = versioned("/repo/a.js", "new", 0)
    clean = versioned("/repo/b.js", "one", 1) * 2
    page.locator("#head").set_input_files(file("versions.lcov", a + b + clean))
    showFiles()
    detail = openEvidence("/repo/a.js")
    expect(detail).to_contain_text("conflicting LCOV source versions")
    expect(detail.locator(".source-overlay")).to_have_count(0)
    expect(openEvidence("/repo/b.js").locator(".source-overlay")).to_have_count(1)
    page.locator("#base").set_input_files(file("old.lcov", a))
    page.locator("#head").set_input_files(file("new.lcov", b))
    expect(page.locator("#kind")).to_contain_text("YOUR REPORTS")
    showFiles()
    detail = openEvidence("/repo/a.js")
    for card, kind in zip(detail.locator(".evidence-side").all(), ["covered", "missed"]):
        tool = overlay(card)
        tool.locator("input").set_input_files(file("a.js", "f();\n"))
        expect(tool.locator(".source-" + kind)).to_have_count(1)
    page.locator("#clear").click()
    # A note cap limits displayed messages, not evidence integrity checks.
    sparse = lcov(("/repo/ok.js", [(1, 1)]))
    prefix = sparse + "".join(f"Q{i}:0\n" for i in range(20))
    changed = "SF:/repo/a.js\nDA:1,1,abc\nend_of_record\nSF:/repo/a.js\nDA:1,0,def\nend_of_record\n"
    page.locator("#head").set_input_files(file("capped.lcov", prefix + changed))
    expect(page.locator("#kind")).to_contain_text("SINGLE PROFILE")
    showFiles()
    detail = openEvidence("/repo/a.js")
    expect(detail).to_contain_text("No source overlay")
    expect(detail.locator(".source-overlay")).to_have_count(0)
    big = lcov(("many.js", [(i, 1) for i in range(1, 201)]))
    page.locator("#head").set_input_files(file("many.lcov", big))
    expect(page.locator("#kind")).to_contain_text("SINGLE PROFILE")
    showFiles()
    detail = openEvidence("many.js")
    expect(detail).to_contain_text("showing 80 of 200 recorded lines")
    local = overlay(detail.locator(".evidence-side"))
    local.locator("input").set_input_files(file("many.js", "x();\n" * 150))
    expect(local.get_by_role("status")).to_contain_text("beyond the end")
    local.locator("input").set_input_files(file("many.js", "x();\n" * 201))
    expect(local.locator(".source-covered")).to_have_count(40)
    expect(local.get_by_role("button", name="Next missed line")).to_be_disabled()
    for _ in range(4):
        local.get_by_role("button", name="Next lines").click()
    expect(local.locator(".source-covered").last.locator("small")).to_have_text("200 · Covered")
    local.get_by_role("button", name="Next lines").click()
    expect(local.locator(".source-unknown small")).to_have_text("201 · No record")
    expect(local.get_by_role("button", name="Next lines")).to_be_disabled()
    assert page.evaluate("document.documentElement.scrollWidth") == 360
    page.locator("#head").set_input_files(file("bad.lcov", "not a report"))
    expect(page.locator("#err")).to_contain_text("Current report:")
    expect(page.locator("#report")).to_be_hidden()
    assert page.locator("#list .file-evidence").count() == 0

    # Go/Cobertura are shown as counts only, not invented line identities.
    page.locator("#demo").click()
    showFiles()
    detail = openEvidence("app/db/db.go")
    expect(detail).to_contain_text("statement blocks")
    expect(detail).not_to_contain_text("Covered line numbers")
    expect(detail.locator(".source-overlay")).to_have_count(0)
    assert not errors, errors
    assert not external, external
    browser.close()
    print("browser_file_evidence: all checks passed (synthetic fixtures only; zero external requests)")
