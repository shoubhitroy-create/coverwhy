"""Offline browser model parity through the actual local Node runtime.

The separate tests/browser_product_workbench.py harness needs a preinstalled
browser and Playwright. The product itself needs neither Node nor Playwright.
"""
from __future__ import annotations

from html.parser import HTMLParser
import json
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest

ROOT = Path(__file__).parent
NODE = shutil.which("node")
PAGE = ROOT / "docs" / "product-diagnostics-workbench.html"
ASSETS = ROOT / "docs" / "product-workbench"
CANARY = "PRIVATE_CANARY_X617"


def cli(*args: str) -> dict:
    proc = subprocess.run([sys.executable, "-m", *args], cwd=ROOT, text=True,
                          capture_output=True, check=True, timeout=20)
    return json.loads(proc.stdout)


def fixtures() -> dict:
    raw = ("Prepare test job\n"
           "ModuleNotFoundError: No module named " + CANARY + "\n"
           "ERROR: No matching distribution found for " + CANARY + "\n"
           "npm ERR! code ENOTFOUND\n"
           "npm error code ETIMEDOUT\n"
           "Process completed with exit code 2.\n"
           "SyntaxError: diagnostic outside browser subset\n"
           "echo npm ERR! code ETIMEDOUT\n")
    with tempfile.TemporaryDirectory() as tmp:
        a, b, long, timed = [Path(tmp)/name for name in ("a.log", "b.log", "long.log", "timed.log")]
        a.write_text(raw, encoding="utf-8")
        b.write_text("npm ERR! code ETIMEDOUT\n", encoding="utf-8")
        long.write_text("x"*4097+"\nnpm ERR! code ETIMEDOUT\n", encoding="utf-8")
        timed.write_text("Ran 1 tests in 0.125s\n", encoding="utf-8")
        diag = cli("coverwhy_logs", "diagnose", str(a), "--json")
        support = subprocess.run([sys.executable, "-m", "triage_output", "support"], cwd=ROOT,
                                 input=json.dumps(diag), text=True, capture_output=True,
                                 check=True, timeout=20)
        # Explicit scope-mismatch example, independent of any real config file.
        contract = ROOT / "examples/config-contract/contract-before.json"
        source = Path(tmp)/"inventory.json"
        source.write_text(json.dumps({"schema":"coverwhy-config-inventory-v1","scope":"other","keys":[]}),
                          encoding="utf-8")
        result = {
            "raw": raw, "diagnose": diag, "head": cli("coverwhy_logs","diagnose",str(b),"--json"),
            "compare": cli("coverwhy_logs","compare",str(a),str(b),"--json"),
            "partial": cli("coverwhy_logs","diagnose",str(long),"--json"),
            "timed": cli("coverwhy_logs","diagnose",str(timed),"--json"),
            "support": json.loads(support.stdout),
            "config": cli("coverwhy_config_contract","check",str(contract),
                          "examples/config-contract/template.env.example","--json"),
            "evolution": cli("coverwhy_config_contract","evolve",str(contract),
                             "examples/config-contract/contract-after.json","--json"),
            "configScopeMismatch": cli("coverwhy_config_contract","check",str(contract),
                                       str(source),"--format","inventory","--json"),
        }
        pr_fixture = ROOT / "examples/pr-health/summary.json"
        if pr_fixture.is_file():
            result["prComplete"] = json.loads(pr_fixture.read_text(encoding="utf-8"))
        return result


class PageAudit(HTMLParser):
    def __init__(self) -> None:
        super().__init__()
        self.ids: set[str] = set()
        self.duplicates: set[str] = set()
        self.labels: set[str] = set()
        self.controls: set[str] = set()
        self.urls: list[str] = []
        self.csp = ""
        self.inline_events: list[str] = []
        self.scripts = 0

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        d = dict(attrs)
        if d.get("id"):
            value = str(d["id"])
            if value in self.ids:
                self.duplicates.add(value)
            self.ids.add(value)
        if tag == "label" and d.get("for"):
            self.labels.add(str(d["for"]))
        if tag in {"input", "textarea", "select"} and d.get("type") != "checkbox":
            self.controls.add(str(d.get("id")))
        for k, v in attrs:
            if k.lower().startswith("on"):
                self.inline_events.append(k)
            if k in {"src", "href"}:
                self.urls.append(str(v))
        if tag == "meta" and str(d.get("http-equiv")).lower() == "content-security-policy":
            self.csp = str(d.get("content"))
        if tag == "script":
            self.scripts += 1
            if "src" not in d:
                self.inline_events.append("inline-script")


class WorkbenchTests(unittest.TestCase):
    def test_static_local_assets_and_accessibility_controls(self) -> None:
        p = PageAudit()
        p.feed(PAGE.read_text(encoding="utf-8"))
        self.assertFalse(p.duplicates)
        self.assertFalse(p.inline_events)
        self.assertEqual(p.scripts, 5)
        self.assertTrue(p.controls <= p.labels)
        self.assertIn("connect-src 'none'", p.csp)
        self.assertIn("object-src 'none'", p.csp)
        self.assertIn("frame-src 'none'", p.csp)
        for url in p.urls:
            self.assertNotIn("://", url)
            self.assertFalse(url.startswith("//"))
            if not url.startswith("#"):
                self.assertTrue((PAGE.parent/url).is_file(), url)
        for file in ("model.js", "workbench.js"):
            text = (ASSETS/file).read_text(encoding="utf-8")
            for word in ("innerHTML", "insertAdjacentHTML", "eval(", "new Function(", "fetch(",
                         "XMLHttpRequest", "localStorage", "sessionStorage", "sendBeacon"):
                self.assertNotIn(word, text)
        self.assertIn("textContent", (ASSETS/"workbench.js").read_text(encoding="utf-8"))

    def test_catalog_and_presets_deterministic(self) -> None:
        for script in ("build_workbench_catalog.py", "build_workbench_samples.py"):
            subprocess.run([sys.executable,"scripts/"+script,"--check"], cwd=ROOT, check=True, timeout=20)
        # The separately assigned PR-health producer is merged only in the
        # combined candidate; the standalone workbench uses its frozen table.
        if (ROOT/"coverwhy_pr_health.py").is_file():
            subprocess.run([sys.executable,"scripts/build_workbench_pr_catalog.py","--check"],
                           cwd=ROOT, check=True, timeout=20)

    @unittest.skipUnless(NODE, "Existing Node executable needed for the browser model parity test")
    def test_model_actual_producer_and_adversarial_parity(self) -> None:
        assert NODE is not None
        proc = subprocess.run([NODE, "tests/product_workbench_model.js"], cwd=ROOT,
                              input=json.dumps(fixtures()), text=True, capture_output=True, timeout=30)
        self.assertEqual(proc.returncode, 0, proc.stderr)
        result = json.loads(proc.stdout)
        self.assertGreaterEqual(result["count"], 20)

    def test_contrast_for_declared_primary_text_palette(self) -> None:
        # A static check of the explicit primary text/bg pairs (not a full
        # native browser accessibility audit).
        def luminance(color: str) -> float:
            rgb = [int(color[i:i+2], 16)/255 for i in (1,3,5)]
            rgb = [v/12.92 if v <= .04045 else ((v+.055)/1.055)**2.4 for v in rgb]
            return sum(x*y for x,y in zip(rgb, (.2126,.7152,.0722)))
        for fg,bg in (("#17213a","#ffffff"),("#46546e","#ffffff"),
                      ("#46546e","#f5f7fb"),("#16367f","#edf3ff"),
                      ("#533c06","#fff7df"),("#ffffff","#224cb6"),("#9b2019","#ffffff")):
            a,b=sorted((luminance(fg),luminance(bg)))
            self.assertGreaterEqual((b+.05)/(a+.05),4.5, (fg,bg))


if __name__ == "__main__":
    unittest.main()
