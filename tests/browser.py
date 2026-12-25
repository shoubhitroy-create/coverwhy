import json
import random
import tempfile
from pathlib import Path

from playwright.sync_api import sync_playwright

import cobertura
import coverwhy
import diagnose
import lcov

with sync_playwright() as w:
    b = w.chromium.launch(channel="chrome")
    p = b.new_page(viewport={"width": 360, "height": 780})
    errors = []
    p.on("pageerror", lambda e: errors.append(str(e)))
    p.on("console", lambda m: m.type == "error" and errors.append(m.text))
    requests = []
    p.on("request", lambda r: requests.append(r.url))
    p.goto(Path("docs/index.html").resolve().as_uri())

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
    for _ in range(5):
        p.keyboard.press("Tab")
        if p.evaluate("document.activeElement.id") == "try":
            break
    assert p.evaluate("document.activeElement.id") == "try"
    p.keyboard.press("Enter")
    assert p.evaluate("document.activeElement.id") == "headline"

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
    print(p.locator("article").inner_text()[:260])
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
    with p.expect_download(timeout=3000) as dl:
        p.locator("#save").click()
    expected_go = coverwhy.compare(
        coverwhy.read_profile(Path("examples/base.out")),
        coverwhy.read_profile(Path("examples/head.out")),
    )
    assert json.loads(dl.value.path().read_text()) == expected_go

    # Compare two real Python coverage.py JSON reports + JSON download exact match
    p.locator("#base").set_input_files("examples/python-base.json")
    p.locator("#head").set_input_files("examples/python-head.json")
    p.get_by_text("YOUR REPORTS · EXECUTABLE LINES").wait_for(timeout=2000)
    with p.expect_download(timeout=3000) as dl_py:
        p.locator("#save").click()
    expected_py = coverwhy.compare(
        coverwhy.read_profile(Path("examples/python-base.json")),
        coverwhy.read_profile(Path("examples/python-head.json")),
    )
    assert json.loads(dl_py.value.path().read_text()) == expected_py

    # Single-profile Python JSON shows __init__.py as N/A (not NaN or crash)
    p.locator("#base").set_input_files([])
    p.locator("#head").set_input_files("examples/python-base.json")
    p.get_by_text("SINGLE PROFILE · EXECUTABLE LINES").wait_for(timeout=2000)
    assert "N/A" in p.locator("#list").inner_text()
    assert "NaN" not in p.locator("article").inner_text()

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
    with p.expect_download(timeout=3000) as dl_html:
        p.locator("#save-html").click()
    html_text = dl_html.value.path().read_text(encoding="utf-8")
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
        assert "NaN" not in p.locator("article").inner_text()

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
        with p.expect_download(timeout=3000) as dl_evil:
            p.locator("#save-html").click()
        evil_html = dl_evil.value.path().read_text(encoding="utf-8")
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
                    notes: r.notes || [], branch: r.branchDataPresent};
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
        }, (path, got)

    # Every real producer fixture parses exactly like the Python parsers, and uploads work
    fixtures = sorted(Path("tests/fixtures").glob("lcov/*.info")) + sorted(
        Path("tests/fixtures").glob("cobertura/*.xml"))
    assert len(fixtures) >= 17
    for path in fixtures:
        # A fresh document per fixture: no stale report to match, and headless
        # Chromium stops delivering downloads after many from one document.
        p.reload()
        parity(path)
        p.locator("#base").set_input_files(str(path))
        p.locator("#head").set_input_files(str(path))
        p.get_by_text("YOUR REPORTS · LINES").wait_for(timeout=2000)
        with p.expect_download(timeout=3000) as dl_fixture:
            p.locator("#save").click()
        report = coverwhy.compare(cli_parse(path), cli_parse(path))
        assert json.loads(dl_fixture.value.path().read_text()) == report, path
        assert p.evaluate("diagnose(state.lastReport)") == diagnose.diagnose(report), path
        no_overflow()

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
    rejected = {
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
    # Rounding never hides a change or fakes 0% / 100%
    for pair in ([(99999, 100000), (100000, 100000)], [(0, 100000), (1, 100000)], [(1, 3), (33333, 100000)]):
        data = [go_text([("a", c, n)]) for c, n in pair]
        wanted = diagnose.diagnose(coverwhy.compare(*[coverwhy.parse_profile(x) for x in data]))
        assert p.evaluate("d => diagnose(compareProfiles(...d.map(x => parseProfile(x))))", data) == wanted

    assert not [u for u in requests if not u.startswith(("file:", "blob:"))], requests
    assert not errors, f"Page errors occurred: {errors}"
    b.close()
    print(
        "Browser checks passed: 100 Go + 100 Python parity pairs, 360px mobile, "
        "single-profile N/A, mixed-metric rejection, duplicate-key detection, "
        "branch notice, XSS HTML export, stale-upload guard, presets, LCOV/Cobertura fixtures, "
        "diagnosis parity, drag and drop, keyboard, no network"
    )
