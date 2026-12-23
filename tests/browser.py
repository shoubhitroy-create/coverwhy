import json
import random
import tempfile
from pathlib import Path

from playwright.sync_api import sync_playwright

import coverwhy

with sync_playwright() as w:
    b = w.chromium.launch(channel="chrome")
    p = b.new_page(viewport={"width": 360, "height": 780})
    errors = []
    p.on("pageerror", lambda e: errors.append(str(e)))
    p.goto(Path("docs/index.html").resolve().as_uri())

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
    p.get_by_text("app/db/db.go").wait_for(timeout=2000)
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

    assert not errors, f"Page errors occurred: {errors}"
    b.close()
    print(
        "Browser checks passed: 100 Go + 100 Python parity pairs, 360px mobile, "
        "single-profile N/A, mixed-metric rejection, duplicate-key detection, "
        "branch notice, XSS HTML export, stale-upload guard"
    )
