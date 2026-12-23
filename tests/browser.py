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

    # Initial demo & 360px mobile layout check
    print(p.locator("article").inner_text()[:260])
    assert p.evaluate("document.documentElement.scrollWidth") == 360

    # Single-profile mode check
    p.locator("#head").set_input_files("examples/head.out")
    p.get_by_text("SINGLE PROFILE · STATEMENTS").wait_for(timeout=2000)
    assert p.evaluate("document.documentElement.scrollWidth") == 360

    # Compare two profiles + JSON download exact match
    for key in ["base", "head"]:
        p.locator("#" + key).set_input_files("examples/" + key + ".out")
    p.get_by_text("YOUR REPORTS · STATEMENTS").wait_for(timeout=2000)
    with p.expect_download(timeout=3000) as dl:
        p.locator("#save").click()
    expected = coverwhy.compare(*[coverwhy.read(Path(f"examples/{x}.out")) for x in ["base", "head"]])
    assert json.loads(dl.value.path().read_text()) == expected

    # Toggle By package + static HTML export check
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

    # XSS escape test in HTML export via temp profile
    with tempfile.TemporaryDirectory() as tmp:
        evil_base = Path(tmp) / "evil_base.out"
        evil_head = Path(tmp) / "evil_head.out"
        evil_base.write_text('mode: set\npkg/<img src=x onerror="alert(1)">/a.go:1.1,2.2 2 0\n', encoding="utf-8")
        evil_head.write_text('mode: set\npkg/<img src=x onerror="alert(1)">/a.go:1.1,2.2 2 1\n', encoding="utf-8")
        p.locator("#base").set_input_files(str(evil_base))
        p.locator("#head").set_input_files(str(evil_head))
        p.get_by_text("YOUR REPORTS · STATEMENTS").wait_for(timeout=2000)
        with p.expect_download(timeout=3000) as dl_evil:
            p.locator("#save-html").click()
        evil_html = dl_evil.value.path().read_text(encoding="utf-8")
        assert "<img" not in evil_html.lower()
        assert "&lt;img" in evil_html

        # Separator normalization collision detection
        col = Path(tmp) / "col.out"
        col.write_text("mode: set\napp/a.go:1.1,2.2 1 1\napp\\a.go:1.1,2.2 1 0\n", encoding="utf-8")
        p.locator("#head").set_input_files(str(col))
        p.locator("#norm").check()
        p.get_by_text("collision", exact=False).wait_for(timeout=2000)
        p.locator("#norm").uncheck()

    # Invalid file error check
    p.locator("#base").set_input_files([])
    p.locator("#head").set_input_files("README.md")
    p.get_by_text("Expected a Go", exact=False).wait_for(timeout=2000)

    # 100 random file + package parity pairs between JS and Python
    random.seed(10)
    pkgs = ["app/api", "app/db", "pkg/core", "."]

    def profile():
        lines = []
        for i in range(random.randint(1, 8)):
            d = random.choice(pkgs)
            path = f"a{i}.go" if d == "." else f"{d}/a{i}.go"
            lines.append(f"{path}:1.1,2.2 {random.randint(1, 30)} {random.randint(0, 2)}")
        return "mode: count\n" + "\n".join(lines)

    for _ in range(100):
        data = [profile(), profile()]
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

    assert not errors, f"Page errors occurred: {errors}"
    b.close()
    print("100 matching file+package pairs, mobile 360px, single-profile, filters, XSS HTML export, collision and error checks passed")
