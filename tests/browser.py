import base64
import json
import os
import random
import re
import tempfile
import time
from pathlib import Path

from playwright.sync_api import sync_playwright

import coverwhy
import diagnose

PREVIEW_LABEL = "Preview: not in the published CLI yet"


def check_published_claims(name, text, released):
    for version in re.findall(r"install coverwhy==([\w.]+)", text):
        assert version == released, f"{name}: wrong published install version {version}"
    for version in re.findall(r"tags/v([\w.]+)\.zip", text):
        assert version == released, f"{name}: wrong published archive {version}"
    assert PREVIEW_LABEL not in text, f"{name}: stale pre-release warning"


with sync_playwright() as w:
    executable = os.getenv("COVERWHY_CHROME")
    launch = {"executable_path": executable} if executable else {"channel": "chrome"}
    b = w.chromium.launch(**launch)
    p = b.new_page(viewport={"width": 360, "height": 780})
    errors = []
    p.on("pageerror", lambda e: errors.append(str(e)))
    p.on("console", lambda m: m.type == "error" and errors.append(m.text))
    requests = []
    p.on("request", lambda r: requests.append(r.url))
    p.goto(Path("docs/index.html").resolve().as_uri() + "#coverage")

    # Chromium's renderer allows 10 downloads per second per frame and silently drops
    # the rest (kBurstDownloadLimit in blink's local_frame.cc). It is a rate limit, not a
    # total, and it hits a page with no CoverWhy code equally (checked below). A person
    # never clicks that fast; this script does, so it spaces its saves.
    last_save = [0.0]

    def save(selector="#save"):
        time.sleep(max(0, last_save[0] + 0.15 - time.monotonic()))
        with p.expect_download(timeout=3000) as download:
            p.locator(selector).click()
        last_save[0] = time.monotonic()
        return download.value.path().read_text(encoding="utf-8")

    def open_all():
        p.evaluate("document.querySelectorAll('details').forEach(d => d.open = true)")

    def no_overflow():
        assert p.evaluate("document.documentElement.scrollWidth") == 360

    # First screen: one headline, one primary button, diagnosis above the numbers
    assert p.locator("h1").count() == 1
    assert p.locator("#try").inner_text() == "Try the demo"
    assert p.evaluate("""[...document.querySelectorAll('button')].filter(
        b => getComputedStyle(b).backgroundColor === 'rgb(17, 89, 79)' && b.offsetParent
             && !b.classList.contains('seg')).map(b => b.id)""") == ["try"]
    assert p.evaluate("$('headline').compareDocumentPosition($('kpis')) & 4")
    assert "less code was measured" in p.locator("#headline").inner_text()
    assert p.locator("#headline").inner_text() in p.locator("#sr-status").text_content()
    assert not p.locator("#files").evaluate("d => d.open")

    # Keyboard: Tab reaches "Try the demo"; Enter moves focus to the result
    for _ in range(12):
        p.keyboard.press("Tab")
        if p.evaluate("document.activeElement.id") == "try":
            break
    assert p.evaluate("document.activeElement.id") == "try"
    p.keyboard.press("Enter")
    assert p.evaluate("document.activeElement.id") == "headline"
    # On a phone the answer and the whole next step are on screen, without scrolling
    box = p.locator("#next-step").bounding_box()
    assert 0 <= box["y"] and box["y"] + box["height"] <= 780, box

    # Headline presets: exact data, same diagnosis as the CLI, never green on a scope change
    expected_presets = {
        "demo": ([8, 20], [8, 10], "pct_up_no_more_covered", "caution"),
        "demo-scope-down": ([8, 10], [8, 20], "pct_down_no_fewer_covered", "caution"),
        "demo-counts": ([8, 20], [4, 10], "unchanged", "caution"),
        "demo-regression": ([8, 10], [5, 10], "coverage_down", "worse"),
    }
    for name, (before, after, code, severity) in expected_presets.items():
        data = p.evaluate("k => [PRESETS[k].base, PRESETS[k].head]", name)
        report = coverwhy.compare(*[coverwhy.parse(x.splitlines()) for x in data])
        assert (report["before"], report["after"]) == (before, after)
        wanted = diagnose.diagnose(report)
        assert (wanted["code"], wanted["severity"]) == (code, severity)
        p.locator("#" + name).click()
        assert p.evaluate("diagnose(state.lastReport)") == wanted
        assert p.locator("#headline").inner_text() == wanted["headline"]
        assert p.locator("#diagnosis").get_attribute("data-severity") == severity
        assert p.locator("#report .pos, #report .fill.good").count() == 0
        open_all()
        no_overflow()
    p.locator("#demo").click()
    open_all()

    # Initial Go deleted-file demo & 360px mobile layout check
    print(p.locator("#report").inner_text()[:260])
    assert p.evaluate("document.documentElement.scrollWidth") == 360
    assert "Net covered statements unchanged" in p.locator("#verdict").inner_text()
    assert "Statement identity is unknown" in p.locator("#verdict").inner_text()

    # Go real-new-test demo
    p.locator("#demo-go-real").click()
    p.get_by_text("GO EXAMPLE · REAL NEW TEST · STATEMENTS").wait_for(timeout=2000)
    assert "Net gain in covered statements" in p.locator("#verdict").inner_text()
    assert "Statement identity is unknown" in p.locator("#verdict").inner_text()
    assert p.evaluate("document.documentElement.scrollWidth") == 360

    # Python deleted-file demo (real coverage.py 7.18.0 numbers)
    p.locator("#demo-py").click()
    p.get_by_text("PYTHON EXAMPLE · DELETED FILE · EXECUTABLE LINES").wait_for(timeout=2000)
    assert "Net covered executable lines unchanged" in p.locator("#verdict").inner_text()
    assert "Line identity is unknown" in p.locator("#verdict").inner_text()
    assert p.evaluate("document.documentElement.scrollWidth") == 360

    # Python # pragma: no cover demo
    p.locator("#demo-py-pragma").click()
    p.get_by_text("PYTHON EXAMPLE · PRAGMA EXCLUSION · EXECUTABLE LINES").wait_for(timeout=2000)
    assert "Excluded lines changed 0 -> 2" in p.locator("#verdict").inner_text()

    # Python real-new-test demo
    p.locator("#demo-py-real").click()
    p.get_by_text("PYTHON EXAMPLE · REAL NEW TEST · EXECUTABLE LINES").wait_for(timeout=2000)
    assert "Net gain in covered executable lines" in p.locator("#verdict").inner_text()
    assert "Line identity is unknown" in p.locator("#verdict").inner_text()

    # Single-profile Go mode check
    p.locator("#head").set_input_files("examples/head.out")
    p.get_by_text("SINGLE PROFILE · STATEMENTS").wait_for(timeout=2000)
    assert p.evaluate("document.documentElement.scrollWidth") == 360

    # Compare two Go profiles + JSON download exact match with CLI
    for key in ["base", "head"]:
        p.locator("#" + key).set_input_files("examples/" + key + ".out")
    p.get_by_text("YOUR REPORTS · STATEMENTS").wait_for(timeout=2000)
    saved_go = save()
    expected_go = coverwhy.compare(
        coverwhy.read_profile(Path("examples/base.out")),
        coverwhy.read_profile(Path("examples/head.out")),
    )
    assert json.loads(saved_go) == expected_go

    # Compare two real Python coverage.py JSON reports + JSON download exact match
    p.locator("#base").set_input_files("examples/python-base.json")
    p.locator("#head").set_input_files("examples/python-head.json")
    p.get_by_text("YOUR REPORTS · EXECUTABLE LINES").wait_for(timeout=2000)
    saved_py = save()
    expected_py = coverwhy.compare(
        coverwhy.read_profile(Path("examples/python-base.json")),
        coverwhy.read_profile(Path("examples/python-head.json")),
    )
    assert json.loads(saved_py) == expected_py

    # Single-profile Python JSON shows __init__.py as N/A (not NaN or crash)
    p.locator("#base").set_input_files([])
    p.locator("#head").set_input_files("examples/python-base.json")
    p.get_by_text("SINGLE PROFILE · EXECUTABLE LINES").wait_for(timeout=2000)
    assert "N/A" in p.locator("#list").inner_text()
    assert "NaN" not in p.locator("#report").inner_text()

    # Incompatible mixed Go + Python reports must fail clearly
    p.locator("#base").set_input_files("examples/base.out")
    p.locator("#head").set_input_files("examples/python-head.json")
    p.get_by_text("Incompatible coverage metrics", exact=False).wait_for(timeout=2000)
    assert p.locator("#report").is_hidden()

    # Re-verify Go comparison, package toggle & static HTML export
    p.locator("#base").set_input_files("examples/base.out")
    p.locator("#head").set_input_files("examples/head.out")
    p.get_by_text("YOUR REPORTS · STATEMENTS").wait_for(timeout=2000)
    p.locator("#view-pkg").click()
    p.get_by_text("Impact by package").wait_for(timeout=2000)
    html_text = save("#save-html")
    assert "default-src 'none'" in html_text
    assert "<script" not in html_text.lower()
    p.locator("#view-file").click()

    # Filters and search
    p.locator("#f-scope").check()
    p.locator("#list").get_by_text("app/db/db.go").wait_for(timeout=2000)
    p.locator("#f-scope").uncheck()
    p.locator("#search").fill("nonexistent-xyz")
    p.get_by_text("No entries match").wait_for(timeout=2000)
    p.locator("#search").fill("")

    # Zero-statement Go row stays N/A in single-profile mode (ee4ab3e regression check)
    with tempfile.TemporaryDirectory() as tmp:
        zero = Path(tmp) / "zero.out"
        zero.write_text("mode: set\napp/a.go:1.1,2.2 2 1\napp/empty.go:1.1,2.2 0 0\n", encoding="utf-8")
        p.locator("#base").set_input_files([])
        p.locator("#head").set_input_files(str(zero))
        p.get_by_text("SINGLE PROFILE · STATEMENTS").wait_for(timeout=2000)
        assert "N/A" in p.locator("#list").inner_text()
        assert "NaN" not in p.locator("#report").inner_text()

        # Duplicate JSON key detection in browser JS
        dup = Path(tmp) / "dup.json"
        dup.write_text(
            '{"meta": {"format": 3}, "files": {"a.py": {"executed_lines": [1], "missing_lines": []}, '
            '"a.py": {"executed_lines": [], "missing_lines": [1]}}}',
            encoding="utf-8",
        )
        p.locator("#head").set_input_files(str(dup))
        p.get_by_text("Duplicate JSON key", exact=False).wait_for(timeout=2000)

        # Branch notice & XSS escape test in Python HTML export
        evil_py = Path(tmp) / "evil.json"
        evil_py.write_text(json.dumps({
            "meta": {"format": 3, "version": "7.18.0", "branch_coverage": True},
            "files": {
                'pkg/<img src=x onerror="alert(1)">.py': {
                    "executed_lines": [1], "missing_lines": [2], "excluded_lines": [3]
                }
            },
        }), encoding="utf-8")
        p.locator("#head").set_input_files(str(evil_py))
        p.get_by_text("Branch data is present", exact=False).wait_for(timeout=2000)
        evil_html = save("#save-html")
        assert "<img" not in evil_html.lower()
        assert "&lt;img" in evil_html
        assert "executable-line coverage only" in evil_html

        # Separator normalization collision detection
        col = Path(tmp) / "col.out"
        col.write_text("mode: set\napp/a.go:1.1,2.2 1 1\napp\\a.go:1.1,2.2 1 0\n", encoding="utf-8")
        p.locator("#base").set_input_files("examples/base.out")
        p.locator("#head").set_input_files(str(col))
        p.locator("#norm").check()
        p.get_by_text("collision", exact=False).wait_for(timeout=2000)
        p.locator("#norm").uncheck()

        # Stale-upload regression check (ee4ab3e): toggling control after error stays hidden
        p.locator("#base").set_input_files([])
        p.locator("#head").set_input_files("README.md")
        p.get_by_text("Expected a Go coverprofile", exact=False).wait_for(timeout=2000)
        p.locator("#norm").check()
        assert p.locator("#report").is_hidden()
        p.locator("#norm").uncheck()

    # 100 random Go file + package parity pairs
    random.seed(10)
    pkgs = ["app/api", "app/db", "pkg/core", "."]

    def go_profile():
        lines = []
        for i in range(random.randint(1, 8)):
            d = random.choice(pkgs)
            path = f"a{i}.go" if d == "." else f"{d}/a{i}.go"
            lines.append(f"{path}:1.1,2.2 {random.randint(1, 30)} {random.randint(0, 2)}")
        return "mode: count\n" + "\n".join(lines)

    for _ in range(100):
        data = [go_profile(), go_profile()]
        r = p.evaluate("(d) => compare(...d.map(parse), {byPackage: true})", data)
        s = coverwhy.compare(*[coverwhy.parse(x.splitlines()) for x in data], by_package=True)
        assert abs(s["delta_pp"] - r["delta_pp"]) < 1e-10
        assert s["scope_changed"] == r["scope_changed"]
        for key, sort_k in [("files", "file"), ("packages", "package")]:
            r[key].sort(key=lambda f: f[sort_k])
            s[key].sort(key=lambda f: f[sort_k])
            assert len(r[key]) == len(s[key])
            for a, c in zip(r[key], s[key]):
                assert abs(a.pop("impact_pp") - c.pop("impact_pp")) < 1e-10 and a == c

    # 100 random Python coverage.py JSON file + package parity pairs
    py_pkgs = ["src/api", "src/db", "src/util", "."]

    def py_profile():
        files = {}
        for i in range(random.randint(1, 8)):
            d = random.choice(py_pkgs)
            path = f"m{i}.py" if d == "." else f"{d}/m{i}.py"
            n = random.randint(1, 20)
            c = random.randint(0, n)
            e = random.randint(0, 4)
            files[path] = {
                "executed_lines": list(range(1, c + 1)),
                "missing_lines": list(range(c + 1, n + 1)),
                "excluded_lines": list(range(n + 1, n + 1 + e)),
            }
        return json.dumps({"meta": {"format": 3, "version": "7.18.0", "branch_coverage": False}, "files": files})

    for _ in range(100):
        data = [py_profile(), py_profile()]
        r = p.evaluate('(d) => compareProfiles(...d.map(x => parseProfile(x, "coverage-py")), {byPackage: true})', data)
        s = coverwhy.compare(*[coverwhy.parse_profile(x, fmt="coverage-py") for x in data], by_package=True)
        assert abs(s["delta_pp"] - r["delta_pp"]) < 1e-10
        assert s["scope_changed"] == r["scope_changed"]
        assert s["excluded_before"] == r["excluded_before"]
        assert s["excluded_after"] == r["excluded_after"]
        for key, sort_k in [("files", "file"), ("packages", "package")]:
            r[key].sort(key=lambda f: f[sort_k])
            s[key].sort(key=lambda f: f[sort_k])
            assert len(r[key]) == len(s[key])
            for a, c in zip(r[key], s[key]):
                assert abs(a.pop("impact_pp") - c.pop("impact_pp")) < 1e-10 and a == c

    p.locator("#clear").click()

    def cli_parse(path):
        return coverwhy.read_profile(path)

    js_parse = """([bytes, name]) => {
        try {
            const r = parseBytes(new Uint8Array(bytes), "auto", name);
            return {format: r.format, unit: r.unit, files: Object.fromEntries(r.files),
                    notes: r.notes || [], branch: r.branchDataPresent, incomplete: r.incomplete || []};
        } catch (e) { return {error: e.message}; }
    }"""

    def parity(path):
        wanted = cli_parse(path)
        got = p.evaluate(js_parse, [list(path.read_bytes()), path.name])
        assert got == {
            "format": wanted.format,
            "unit": wanted.unit,
            "files": {k: list(v) for k, v in wanted.files.items()},
            "notes": list(wanted.notes),
            "branch": wanted.branch_data_present,
            "incomplete": [list(x) for x in wanted.incomplete],
        }, (path, got)

    # Every real producer fixture parses exactly like the Python parsers, and uploads work
    fixtures = sorted(Path("tests/fixtures").glob("lcov/**/*.info")) + sorted(
        Path("tests/fixtures").glob("cobertura/**/*.xml"))
    assert len(fixtures) >= 17
    for path in fixtures:
        parity(path)
        p.locator("#base").set_input_files(str(path))
        p.locator("#head").set_input_files(str(path))
        p.get_by_text("YOUR REPORTS · LINES").wait_for(timeout=2000)
        saved = save()
        report = coverwhy.compare(cli_parse(path), cli_parse(path))
        assert json.loads(saved) == report, path
        assert p.evaluate("diagnose(state.lastReport)") == diagnose.diagnose(report), path
        no_overflow()

    # Native coverage.py provides a raw statement percentage separately
    # from the blended and display percentages. Do not accept conflicting
    # explicit line-only summary evidence, even after integer counters match.
    with tempfile.TemporaryDirectory() as tmp:
        source = Path("tests/fixtures/branch-evidence/coveragepy.json")
        doc = json.loads(source.read_text(encoding="utf-8"))
        for entry in doc["files"].values():
            entry["missing_lines"] = []
            entry["summary"]["missing_lines"] = 0
            entry["summary"]["num_statements"] = entry["summary"]["covered_lines"]
        doc["totals"]["missing_lines"] = 0
        doc["totals"]["num_statements"] = doc["totals"]["covered_lines"]
        for fix_file in (False, True):
            if fix_file:
                for entry in doc["files"].values():
                    entry["summary"]["percent_statements_covered"] = 100.0
            path = Path(tmp) / "stale-line-percentage.json"
            path.write_text(json.dumps(doc), encoding="utf-8")
            try:
                cli_parse(path)
                raise AssertionError("contradictory raw line percent accepted by CLI")
            except ValueError as exc:
                assert "summary.percent_statements_covered" in str(exc)
            got = p.evaluate(js_parse, [list(path.read_bytes()), path.name])
            assert "summary.percent_statements_covered" in got.get("error", ""), got
        # If all line-only evidence agrees, do not use the combined branch
        # percentage to reject the ordinary line metric.
        doc["totals"]["percent_statements_covered"] = 100.0
        path.write_text(json.dumps(doc), encoding="utf-8")
        parity(path)

    # Real coverage.py XML, deliberately remove only its two missed line
    # rows while retaining the native root denominator. Observed counts
    # remain 8/8, but missing evidence must stay visible like the CLI.
    with tempfile.TemporaryDirectory() as tmp:
        native = Path("tests/fixtures/cobertura/coveragepy.xml").read_text(encoding="utf-8")
        truncated = re.sub(r'^\s*<line number="(?:8|12)" hits="0"\s*/>\s*$', "", native, flags=re.M)
        path = Path(tmp) / "single-root-lost-lines.xml"
        path.write_text(truncated, encoding="utf-8")
        profile = cli_parse(path)
        assert list(map(sum, zip(*profile.files.values()))) == [8, 8]
        assert profile.incomplete and "coverage records may be missing" in profile.incomplete[0][1]
        parity(path)
        p.locator("#base").set_input_files("tests/fixtures/cobertura/coveragepy.xml")
        p.locator("#head").set_input_files(str(path))
        expected = coverwhy.compare(cli_parse(Path("tests/fixtures/cobertura/coveragepy.xml")), profile)
        p.wait_for_function("() => state.lastReport && state.lastReport.after[1] === 8 && !!state.lastReport.incomplete",
                            timeout=3000)
        assert json.loads(save()) == expected
        assert p.evaluate("diagnose(state.lastReport)") == diagnose.diagnose(expected)

    # Reports from the producers added for 0.7.1
    for path in sorted(Path("tests/fixtures/v071").iterdir()):
        if path.suffix != ".md":
            parity(path)

    # A PHP/type-named class can alias a different file from another root.
    # The declared denominator exceeding merged records makes that ambiguous.
    with tempfile.TemporaryDirectory() as tmp:
        path = Path(tmp) / "php-shared.xml"
        xml = ('<coverage lines-valid="2" lines-covered="1"><sources><source>/src/a</source><source>/src/b</source></sources>'
               '<packages><package name="Shop"><classes><class name="Cart" filename="Cart.php"><lines><line number="1" hits="1"/></lines></class>'
               '<class name="OtherCart" filename="Cart.php"><lines><line number="1" hits="0"/></lines></class></classes></package></packages></coverage>')
        path.write_text(xml, encoding="utf-8")
        parity(path)
        assert cli_parse(path).incomplete
        equal = xml.replace('lines-valid="2"', 'lines-valid="1"')
        for variant in (equal.replace('lines-covered="1"', 'lines-covered="0"'),
                        equal.replace('<coverage ', '<coverage line-rate="0.5" '),
                        equal.replace('lines-valid="1"', 'lines-valid="bad"')):
            path.write_text(variant, encoding="utf-8")
            parity(path)
            assert cli_parse(path).incomplete
        for variant in (equal, equal.replace(' lines-valid="1" lines-covered="1"', '')):
            path.write_text(variant, encoding="utf-8")
            parity(path)
            assert not cli_parse(path).incomplete

    # LCOV detection: the first line that is neither blank nor a # comment decides
    record = "SF:a.js\nDA:1,1\nDA:2,0\nend_of_record\n"
    with tempfile.TemporaryDirectory() as tmp:
        for i, (prefix, encoding) in enumerate((
            ("", "utf-8-sig"), ("TN:\n", "utf-8"), ("# made by a tool\n", "utf-8"), ("\n \r\n\n", "utf-8"),
            ("# one\n\n#two\r\n\nTN:t\n", "utf-8-sig"), ("#" + "x" * 2000 + "\n", "utf-8"),
        )):
            path = Path(tmp) / f"{i}.info"
            path.write_bytes((prefix + record).encode(encoding))
            assert p.evaluate(js_parse, [list(path.read_bytes()), path.name]).get("format") == "lcov", prefix
            parity(path)
        for i, content in enumerate(("# only a comment\n", "# c\nhello\n" + record, "DA:1,1\n" + record,
                                     "# c\nmode: set\na.go:1.1,2.2 1 1\n")):
            path = Path(tmp) / f"bad{i}.txt"
            path.write_text(content, encoding="utf-8")
            assert "error" in p.evaluate(js_parse, [list(content.encode()), path.name]), content
            try:
                cli_parse(path)
            except ValueError:
                continue
            raise AssertionError(f"CLI accepted {content!r}")

    # Saving 40 times from one document always delivers the report on screen
    names = list(expected_presets)
    for i in range(40):
        p.locator("#" + names[i % 4]).click()
        saved = json.loads(save())
        assert (saved["before"], saved["after"]) == expected_presets[names[i % 4]][:2], i

    # The burst limit is the browser's: a page without CoverWhy code loses the same clicks,
    # and saving works again one second later.
    def burst(page):
        got = []
        page.on("download", lambda d: got.append(d))
        page.evaluate("() => { for (let i = 0; i < 30; i++) document.getElementById('save').click(); }")
        page.wait_for_timeout(1100)
        return len(got)

    plain = b.new_page()
    plain.set_content("""<button id="save">Save</button><script>
        document.getElementById("save").onclick = () => {
            const a = document.createElement("a");
            a.href = URL.createObjectURL(new Blob(["x"]));
            a.download = "x.txt";
            a.click();
        };</script>""")
    ours = b.new_page()  # fresh documents: an unfinished count carries over between bursts
    ours.goto(p.url)
    counts = [burst(ours), burst(plain)]
    assert counts[0] == counts[1] > 0, counts
    plain.close()
    with ours.expect_download(timeout=3000) as recovered:
        ours.locator("#save").click()
    assert json.loads(recovered.value.path().read_text())["after"] == [8, 10]
    ours.close()

    # Every result shows one plain next step without opening anything
    def next_step():
        assert p.locator("#next-step").is_visible()
        return p.locator("#next-step").inner_text()

    p.evaluate("document.querySelectorAll('details').forEach(d => d.open = false)")
    for name, words in (("demo", "only one report"), ("demo-scope-down", "only one report"),
                        ("demo-regression", "fewer covered statements"), ("demo-py-pragma", "newly excluded"),
                        ("demo-go-real", "newly covered")):
        p.evaluate("n => document.getElementById(n).click()", name)
        assert words in next_step(), (name, next_step())
    p.locator("#base").set_input_files("examples/head.out")
    p.locator("#head").set_input_files("examples/head.out")
    p.get_by_text("Coverage did not change", exact=False).first.wait_for(timeout=2000)
    assert "nothing to fix" in next_step()
    p.locator("#base").set_input_files([])
    p.get_by_text("SINGLE PROFILE", exact=False).wait_for(timeout=2000)
    assert "Add a previous report" in next_step()
    # Only the previous report chosen: ask for the other one, and do not scroll away from the pickers
    p.locator("#base").set_input_files("examples/head.out")
    p.get_by_text("Coverage did not change", exact=False).first.wait_for(timeout=2000)
    p.evaluate("window.scrollTo(0, document.body.scrollHeight)")
    before_scroll = p.evaluate("scrollY")
    p.locator("#head").set_input_files([])
    p.get_by_text("Add the current report below", exact=False).first.wait_for(timeout=2000)
    assert p.evaluate("scrollY") > 0 and before_scroll > 0
    p.evaluate("document.getElementById('demo').click()")
    assert "Files only in the previous report" in p.locator("#facts").text_content()

    # Edge cases: accepted input matches; malformed, DTD and entity input is rejected by both
    body = ('<coverage{a}><packages><package><classes><class filename="a.py">{m}<lines>'
            '<line number="1" hits="1"/><line number="2" hits="0"/></lines></class>'
            '</classes></package></packages></coverage>')
    good = body.format(a="", m="")
    doctype = '<!DOCTYPE coverage SYSTEM "http://example.invalid/coverage-04.dtd">'
    accepted = {
        "plain.xml": good.encode(),
        "doctype.xml": ('<?xml version="1.0"?>\n<!-- c -->\n' + doctype + good).encode(),
        "utf16.xml": good.encode("utf-16"),
        "notes.xml": body.format(a=' line-rate="0.9" lines-valid="7"', m="").encode(),
        "methods.xml": body.format(
            a="", m='<methods><method><lines><line number="2" hits="3"/><line number="9" hits="1"/>'
                    '</lines></method></methods>').encode(),
        "merge.info": b"SF:a\nDA:1,0\nDA:1,2\nLF:9\nXYZ:1\nBRDA:1,0,0,-\nend_of_record\nSF:a\nDA:2,0\nend_of_record\n",
    }
    accepted["joined.info"] = b"SF:a\nFN:1,foSF:b\nFN:2,NSF::x()\nDA:1,1\nend_of_record\n"
    accepted["latin1.xml"] = ('<?xml version="1.0" encoding="iso-8859-1"?>' + good.replace("a.py", "\xe9.py")).encode("latin-1")
    accepted["joined-more.info"] = (b"# xSF:c\nSF:a\nDA:1,1\nVER:1SF:b\nMCF:1DA:3,1\nDA:4,1,abcSF:q\nFNDA:1,fDA:3,1\n"
                                    b"BRDA:1,0,0,1\nFNDA:2,NSF::x\nend_of_record\n")
    accepted["rate.xml"] = body.format(a=' line-rate="5E-1" lines-valid="2"', m="").encode()
    accepted["rate-plus.xml"] = body.format(a=' line-rate="0.05E+01"', m="").encode()
    accepted["namespace.xml"] = body.format(a=' xmlns="urn:x" xmlns:p="' + "u" * 256 + '"', m="").encode()
    rejected = {
        "namespace-long.xml": body.format(a=' xmlns:p="' + "u" * 257 + '"', m="").encode(),
        "joined-da.info": b"SF:a\nDASF:b\nDA:1,1\nend_of_record\n",
        "entity.xml": ('<!DOCTYPE coverage [<!ENTITY x "a.py">]>' + good).encode(),
        "subset.xml": ('<!DOCTYPE coverage SYSTEM "x" [<!ENTITY x "y">]>' + good).encode(),
        "external.xml": ('<!DOCTYPE coverage [<!ENTITY x SYSTEM "file:///etc/passwd">]>' + good).encode(),
        "undefined.xml": (doctype + good.replace("a.py", "&x;")).encode(),
        "utf16entity.xml": ('<!DOCTYPE coverage [<!ENTITY x "y">]>' + good).encode("utf-16"),
        "otherroot.xml": ('<!DOCTYPE html SYSTEM "x">' + good).encode(),
        "truncated.xml": good[:-5].encode(),
        "clover.xml": b"<coverage><project/></coverage>",
        "misplaced.xml": b'<coverage><packages><line number="1" hits="1"/></packages></coverage>',
        "badline.xml": good.replace('number="1"', 'number="0"').encode(),
        "truncated.info": b"SF:a\nDA:1,1\n",
        "badda.info": b"SF:a\nDA:0,1\nend_of_record\n",
        "summaryonly.info": b"SF:a\nLF:2\nend_of_record\n",
        "latin.info": b"SF:\xff\nDA:1,1\nend_of_record\n",
    }
    with tempfile.TemporaryDirectory() as tmp:
        for name, content in {**accepted, **rejected}.items():
            path = Path(tmp) / name
            path.write_bytes(content)
            if name in accepted:
                parity(path)
                continue
            try:
                cli_parse(path)
            except ValueError:
                pass
            else:
                raise AssertionError(f"CLI accepted {name}")
            assert "error" in p.evaluate(js_parse, [list(content), name]), name
        p.locator("#base").set_input_files([])
        p.locator("#head").set_input_files(str(Path(tmp) / "entity.xml"))
        p.get_by_text("entities and external references are forbidden", exact=False).wait_for(timeout=2000)

    # Every known fuzzing case: the page and the CLI both give the recorded result
    cases = json.loads(Path("tests/browser_parity_cases.json").read_text(encoding="utf-8"))["cases"]
    assert len(cases) >= 28
    with tempfile.TemporaryDirectory() as tmp:
        for case in cases:
            if "base64" in case:
                content = base64.b64decode(case["base64"])
            elif "repeat" in case:
                before, char, count, after = case["repeat"]
                content = (before + char * count + after).encode()
            else:
                content = case["text"].encode()
            path = Path(tmp) / case["file"]
            path.write_bytes(content)
            exclude = case.get("exclude", [])
            page = p.evaluate("""([bytes, name, exclude]) => {
                let profile;
                try { profile = parseBytes(new Uint8Array(bytes), "auto", name); }
                catch (e) { return "reject"; }
                const pair = compareProfiles(profile, profile, {exclude, byPackage: true});
                return {single: inspectProfileData(profile, {exclude}), pair, diagnosis: diagnose(pair)};
            }""", [list(content), path.name, exclude])
            try:
                profile = cli_parse(path)
            except ValueError:
                assert case["cli"] == page == "reject", (case["name"], page)
                continue
            single = coverwhy.inspect_profile(profile, exclude=exclude)
            pair = coverwhy.compare(profile, profile, exclude=exclude, by_package=True)
            recorded = {"total": single["total"], "files": [row["file"] for row in single["files"]],
                        **{key: single[key] for key in ("notes", "incomplete") if key in single}}
            assert recorded == case["cli"], (case["name"], recorded)
            assert page == {"single": single, "pair": pair, "diagnosis": diagnose.diagnose(pair)}, (case["name"], page)

    # Real coverage.py reports: renamed relative source roots share raw
    # filename labels, even though the native JSON identifies different files.
    scope_fixtures = Path("tests/fixtures/cobertura-relative-scope")
    alpha, beta = [(scope_fixtures / name).read_text(encoding="utf-8") for name in ("alpha.xml", "beta.xml")]
    for data in (
        [alpha, beta], [alpha, beta.replace(">beta</source>", ">alpha</source>")],
        [alpha.replace(">alpha</source>", ">./alpha</source>"),
         beta.replace(">beta</source>", ">alpha/</source>")],
        [alpha.replace(">alpha</source>", ">/ci/job1</source>"),
         beta.replace(">beta</source>", ">/ci/job2</source>")],
    ):
        report = coverwhy.compare(*[coverwhy.parse_profile(text, "cobertura") for text in data])
        got = p.evaluate("""data => {
            const report=compareProfiles(...data.map(x=>parseProfile(x,"cobertura")));
            return {report, diagnosis:diagnose(report)};
        }""", data)
        assert got == {"report": report, "diagnosis": diagnose.diagnose(report)}, got

    # Outside the root only space, comments and processing instructions are allowed, as in the CLI,
    # and many of them must not take quadratic time (400 KB of comments once took 15 s)
    one = body.format(a="", m="")
    with tempfile.TemporaryDirectory() as tmp:
        path = Path(tmp) / "outside.xml"
        for extra in ("", " \n", "<!--a-->", "<!-- & </b> -->", "<?a <? ?>", "<?a?>", "x", "&#32;", "&amp;", "<b/>", "</w>", "</w><w>",
                      "<![CDATA[ ]]>", "<!--a--b-->", "<!--a--->", "<!--", "<?a", "<?xml version='1.0'?>", "<?XML?>",
                      "<?1?>", "<!--\x01-->", "\xa0", doctype, "<!--a-->&#32;<!--b-->", "<!-- & -->&#32;"):
            for content in (extra + one, one + extra, doctype + extra + one, extra + doctype + one,
                            '<?xml version="1.0"?>' + extra + one, '<?xml version="1.0"?>' + doctype + extra + one + extra):
                path.write_text(content, encoding="utf-8")
                try:
                    cli_parse(path)
                except ValueError:
                    assert "error" in p.evaluate(js_parse, [list(content.encode()), path.name]), content
                else:
                    parity(path)
    for many in ("<!--a-->" * 50000, "<?a?>" * 80000, "<!--a--> \n" * 40000):
        for content in (many + one, one + many, doctype + many + one, '<?xml version="1.0"?>' + many + doctype + many + one):
            took = p.evaluate("""text => {
                const start = performance.now();
                if (parseProfile(text, "cobertura").files.size !== 1) throw Error("wrong result");
                return performance.now() - start;
            }""", content)
            assert took < 3000, (content[:40], took)

    # 130,000 changed files: the list and the HTML export must not overflow the call stack
    drawn = p.evaluate("""() => {
        const text = hit => "mode: set\\n" + Array.from({length: 130000}, (_, i) => `d/f${i}.go:1.1,2.2 1 ${hit}`).join("\\n");
        const report = compareProfiles(parseProfile(text(0), "go"), parseProfile(text(1), "go"));
        renderReport(report, "TEST");
        return [report.files.length, document.querySelectorAll("#list .file").length, buildStaticHtml(report).includes("d/f129999.go")];
    }""")
    assert drawn == [130000, 100, True], drawn
    p.locator("#clear").click()

    # Drag and drop fills the previous and current report pickers
    p.locator("#clear").click()
    for zone, name in (("#drop-base", "examples/base.out"), ("#drop-head", "examples/head.out")):
        p.evaluate("""([zone, text]) => {
            const dt = new DataTransfer();
            dt.items.add(new File([text], "r.out"));
            document.querySelector(zone).dispatchEvent(
                new DragEvent("drop", {bubbles: true, cancelable: true, dataTransfer: dt}));
        }""", [zone, Path(name).read_text()])
    p.get_by_text("YOUR REPORTS · STATEMENTS").wait_for(timeout=2000)

    # Diagnosis parity on random pairs in all four formats
    def lcov_text(files):
        return "".join(
            f"SF:{name}\n" + "".join(f"DA:{i + 1},{int(i < c)}\n" for i in range(n)) + "end_of_record\n"
            for name, c, n in files)

    def xml_text(files):
        return "<coverage><packages><package><classes>" + "".join(
            f'<class filename="{name}"><lines>'
            + "".join(f'<line number="{i + 1}" hits="{int(i < c)}"/>' for i in range(n))
            + "</lines></class>" for name, c, n in files
        ) + "</classes></package></packages></coverage>"

    def go_text(files):
        rows = []
        for name, c, n in files:
            rows += [f"{name}:1.1,2.2 {c} 1", f"{name}:3.1,4.2 {n - c} 0"]
        return "mode: set\n" + "\n".join(rows)

    def py_text(files):
        return json.dumps({"meta": {"format": 3}, "files": {
            name: {"executed_lines": list(range(1, c + 1)), "missing_lines": list(range(c + 1, n + 1)),
                   "excluded_lines": list(range(n + 1, n + 1 + random.choice((0, 0, 2))))}
            for name, c, n in files}})

    random.seed(30)
    seen = set()

    def random_files():
        out = []
        for name in random.sample(["a", "b", "c/d", "c/e", "\U0001f600", "\uff41"], random.randint(1, 5)):
            n = random.choice((1, 3, 4, 7, 300))
            out.append((name, random.randint(0, n), n))
        return out

    for make in (go_text, py_text, lcov_text, xml_text):
        for i in range(150):
            base = random_files()
            head = base if i % 10 == 0 else random_files()
            if i % 3 == 0:
                head = [(name, random.randint(0, n), n) for name, _, n in base]
            data = [make(base), make(head)]
            report = coverwhy.compare(*[coverwhy.parse_profile(x) for x in data])
            wanted = diagnose.diagnose(report)
            got = p.evaluate("d => diagnose(compareProfiles(...d.map(x => parseProfile(x))))", data)
            assert got == wanted, (data, got, wanted)
            seen.add(wanted["code"])
    assert seen == {"pct_up_no_more_covered", "pct_down_no_fewer_covered", "coverage_up",
                    "coverage_down", "unchanged"}, seen
    # Equal measured counts can hide a swap of covered line identities.
    data = ["SF:swap.py\nDA:1,1\nDA:2,0\nend_of_record\n",
            "SF:swap.py\nDA:1,0\nDA:2,1\nend_of_record\n"]
    wanted = diagnose.diagnose(coverwhy.compare(*[coverwhy.parse_profile(x) for x in data]))
    assert "Coverage counts did not change" in wanted["headline"]
    assert any("same lines" in text for text in wanted["checks"])
    assert p.evaluate("d => diagnose(compareProfiles(...d.map(x => parseProfile(x))))", data) == wanted
    step = p.evaluate("d => { const r=compareProfiles(...d.map(x => parseProfile(x))); return nextStep(r,diagnose(r)); }", data)
    assert "does not show the same lines ran" in step and "nothing to fix" not in step

    # Rounding never hides a change or fakes 0% / 100%
    for pair in ([(99999, 100000), (100000, 100000)], [(0, 100000), (1, 100000)], [(1, 3), (33333, 100000)]):
        data = [go_text([("a", c, n)]) for c, n in pair]
        wanted = diagnose.diagnose(coverwhy.compare(*[coverwhy.parse_profile(x) for x in data]))
        assert p.evaluate("d => diagnose(compareProfiles(...d.map(x => parseProfile(x))))", data) == wanted

    # The real production page, even before scripts execute, advertises the published CLI.
    html = Path("docs/index.html").read_text(encoding="utf-8")
    # Candidate builds must not tell visitors to install an unpublished package.
    # Update this alongside the site pins after PyPI publication is verified.
    released = "0.8.0"
    assert p.evaluate("RELEASED_VERSION") == released
    assert PREVIEW_LABEL not in html
    open_all()
    assert p.locator("#install").inner_text().splitlines() == [
        f"pip install coverwhy=={released}", "coverwhy base.out head.out --explain"]
    assert p.locator("#format option").all_text_contents()[3:] == ["LCOV tracefile", "Cobertura XML"]
    no_overflow()
    for name in ("README.md", "docs/try-it.md"):
        check_published_claims(name, Path(name).read_text(encoding="utf-8"), released)

    # Optional accessibility audit: AXE_PATH=.../axe-core/axe.min.js (npm pack axe-core). Never shipped.
    if os.environ.get("AXE_PATH"):
        axe = Path(os.environ["AXE_PATH"]).read_text(encoding="utf-8")
        for width in (360, 390, 1280):
            p.set_viewport_size({"width": width, "height": 800})
            for name in ("demo", "demo-regression", "demo-go-real", "clear"):
                p.evaluate("n => document.getElementById(n).click()", name)
                open_all()
                p.evaluate(axe)
                found = p.evaluate("async () => (await axe.run()).violations.map("
                                   "v => [v.id, v.impact, v.nodes.map(n => n.target.join(' '))])")
                assert not found, (width, name, found)
        print("axe-core: no violations")

    # A regenerated report picked again from the same path is read again
    with tempfile.TemporaryDirectory() as tmp:
        again = Path(tmp) / "coverage.out"

        def pick():
            with p.expect_file_chooser() as chooser:
                p.locator("#head").click()
            chooser.value.set_files(str(again))

        p.locator("#clear").click()
        p.locator("#base").set_input_files("examples/base.out")
        again.write_text("mode: set\na.go:1.1,2.2 1 0\n", encoding="utf-8")
        pick()
        p.locator("#change", has_text="-40.000 pp").wait_for(timeout=2000)
        again.write_text("mode: set\na.go:1.1,2.2 1 1\n", encoding="utf-8")
        pick()
        p.locator("#change", has_text="+60.000 pp").wait_for(timeout=2000)

        # Opening a picker and cancelling keeps both reports, by click or by Space
        for open_picker in (lambda: p.locator("#head").click(), lambda: p.locator("#base").press("Space")):
            with p.expect_file_chooser():
                open_picker()  # no file is chosen: the dialog is cancelled
            p.locator("#norm").evaluate("e => e.click()")  # recompute from what is still chosen
            assert p.locator("#report").is_visible()
            assert p.locator("#kind").text_content() == "YOUR REPORTS · STATEMENTS"
            assert p.locator("#change").text_content() == "+60.000 pp"
        # Re-picking one side does not read the other again; a failed read clears the old result
        p.evaluate("""() => {
            window.realRead = File.prototype.arrayBuffer;
            window.readNames = [];
            File.prototype.arrayBuffer = function () {
                readNames.push(this.name);
                return Promise.reject(new DOMException("changed", "NotReadableError"));
            };
        }""")
        pick()
        p.get_by_text("Current report: could not read the file").wait_for(timeout=2000)
        assert p.locator("#report").is_hidden()
        assert p.evaluate("readNames") == ["coverage.out"]
        p.evaluate("() => { File.prototype.arrayBuffer = window.realRead; }")
        pick()
        p.locator("#change", has_text="+60.000 pp").wait_for(timeout=2000)

        # The page words the separator note for its own checkbox
        p.locator("#clear").click()
        windows = Path(tmp) / "windows.out"
        windows.write_text("mode: set\napp\\a.go:1.1,2.2 1 1\n", encoding="utf-8")
        unix = Path(tmp) / "unix.out"
        unix.write_text("mode: set\napp/a.go:1.1,2.2 1 1\n", encoding="utf-8")
        p.locator("#base").set_input_files(str(windows))
        p.locator("#head").set_input_files(str(unix))
        p.locator("#notes", has_text="Normalize separators").wait_for(timeout=2000)
        assert "--normalize" not in p.locator("#notes").text_content() + save("#save-html")
        assert "--normalize-separators" in json.loads(save())["notes"][0]

        big = Path(tmp) / "big.out"
        big.write_bytes(b"x" * (10 * 1024 * 1024 + 1))
        p.locator("#head").set_input_files(str(big))
        p.get_by_text("Current report: Use the CLI for files over 10 MiB.").wait_for(timeout=2000)

    p.locator("#clear").click()
    p.evaluate("""() => {
        const dt = new DataTransfer();
        for (const name of ["a.out", "b.out"]) dt.items.add(new File(["mode: set\\na.go:1.1,2.2 1 1\\n"], name));
        document.querySelector("#drop-base").dispatchEvent(
            new DragEvent("drop", {bubbles: true, cancelable: true, dataTransfer: dt}));
    }""")
    p.get_by_text("only the first of the dropped files is used").wait_for(timeout=2000)

    # Exact rounding ties print as the CLI prints them
    ties = [(1, 160), (1, 800), (3, 160), (7, 160), (1, 16), (3, 3200), (0, 7), (5, 5)]
    assert p.evaluate("t => t.map(([x, n]) => fmtPct(100 * x / n))", ties) == [f"{100 * x / n:.2f}%" for x, n in ties]
    values = [x / 64 for x in range(-700, 701)] + [0.0005, 2.675, -7.8125]
    assert p.evaluate("v => v.map(pp)", values) == [
        ("+" if v > 0 else "") + f"{v:+.3f}".lstrip("+") + " pp" for v in values]

    # Only an exact 0 or 100 reads as 0 or 100, with the CLI's digits
    near = [(99999, 100000), (1, 100000), (19999, 20000), (9999, 10000), (10**15 - 1, 10**15),
            (1, 10**15), (7, 7), (0, 7), (199999, 200000), (1, 200000), (1, 3)]
    assert p.evaluate("t => t.map(([x, n]) => countText(x, n))", near) == [
        coverwhy._percent_text(100 * x / n, x in (0, n)) for x, n in near]
    assert p.evaluate("t => t.map(([x, n]) => fmtPct(100 * x / n))", near) == [
        coverwhy.format_pct(100 * x / n) for x, n in near]
    p.locator("#clear").click()
    p.locator("#head").set_input_files([{"name": "near.info", "mimeType": "text/plain", "buffer": (
        "SF:a\n" + "".join(f"DA:{i},{int(i > 1)}\n" for i in range(1, 100001)) + "end_of_record\n").encode()}])
    p.locator("#change", has_text="99.999%").wait_for(timeout=2000)
    assert "100.00%" not in p.locator("#report").text_content()
    near_html = save("#save-html")
    assert "99.999%" in near_html and "100.00%" not in near_html

    # Path notes and the delta match the CLI in every format
    pairs = ((["src\\a.py", "src\\b.py"], ["src/a.py", "src/b.py"]), (["src/a.py"], ["/ci/src/a.py"]),
             (["/x/a.py"], ["/y/a.py"]), (["src\\a.py"], ["src/c.py"]))
    for make in (go_text, py_text, lcov_text, xml_text):
        for base, head in pairs:
            random.seed(1)
            data = [make([(n, 1, 3) for n in base]), make([(n, 1, 7) for n in head])]
            wanted = coverwhy.compare(*[coverwhy.parse_profile(x) for x in data])
            got = p.evaluate("d => compareProfiles(...d.map(x => parseProfile(x)))", data)
            assert (got.get("notes"), got["delta_pp"]) == (wanted.get("notes"), wanted["delta_pp"]), (data, got)

    # Uploads of the wrong file say what it is
    p.locator("#clear").click()
    jacoco = ('<?xml version="1.0"?><!DOCTYPE report PUBLIC "-//JACOCO//DTD Report 1.1//EN" "report.dtd">'
              '<report name="x"/>')
    with tempfile.TemporaryDirectory() as tmp:
        for name, content, words in (
            (".coverage", b"SQLite format 3\x00\x10\x00\x9d", "coverage json"),
            ("coverage-final.json", b'{"/a.js": {"statementMap": {}, "s": {}}}', "Istanbul coverage-final.json"),
            (".resultset.json", b'{"RSpec": {"coverage": {}, "timestamp": 1}}', "SimpleCov"),
            ("coverage-summary.json", b'{"total": {"lines": {"pct": 1}}}', "totals only"),
            ("jacoco.xml", jacoco.encode(), "JaCoCo XML report"),
            ("index.html", b"<!DOCTYPE html><html></html>", "HTML page"),
        ):
            path = Path(tmp) / name
            path.write_bytes(content)
            p.locator("#head").set_input_files(str(path))
            p.locator("#err", has_text=words).wait_for(timeout=2000)

    assert not [u for u in requests if not u.startswith(("file:", "blob:"))], requests
    assert not errors, f"Page errors occurred: {errors}"
    b.close()
    print(
        "Browser checks passed: 100 Go + 100 Python parity pairs, 360px mobile, "
        "single-profile N/A, mixed-metric rejection, duplicate-key detection, "
        "branch notice, XSS HTML export, stale-upload guard, presets, LCOV/Cobertura fixtures, "
        f"diagnosis parity, {len(cases)} fuzzing cases, LCOV detection, 40 repeated saves, release labels, next steps, drag and drop, keyboard, no network"
    )
