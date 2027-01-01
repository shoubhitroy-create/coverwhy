"""Actual local Chromium verification of the standalone comparison dashboard.

Run with prior actual source comparison result fixtures:
  PYTHONPATH=. COVERWHY_CHROME=/path/to/chromium python -B tests/browser_test_window_comparison.py --fixtures /private/comparator-replay --receipts /tmp/browser-evidence
No remote pages or external requests; no package entrypoint changed.
"""
from __future__ import annotations

import argparse
import json
import os
from pathlib import Path
import re
import tempfile

from playwright.sync_api import sync_playwright, expect

ROOT = Path(__file__).resolve().parents[1]


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--fixtures", required=True, type=Path, help="directory of explicitly generated saved comparison outcomes")
    parser.add_argument("--receipts", required=True, type=Path)
    args=parser.parse_args(); fixtures=args.fixtures.resolve(); receipts=args.receipts.resolve();receipts.mkdir(parents=True,exist_ok=True)
    chrome=os.environ.get("COVERWHY_CHROME")
    names={"ready":"controlled-20-sample-window-shifts.stdout", "one":"controlled-one-sided-cohorts.stdout",
           "sparse":"native-pytest-filtered-sparse-windows.stdout", "blocked":"native-partial-window-block.stdout",
           "rejected":"complete-cohort-required.stdout", "limited":"controlled-limited.stdout"}
    source={k:fixtures/v for k,v in names.items()}
    assert all(p.is_file() for p in source.values())
    cases=[]; errors=[]; requests=[]
    with tempfile.TemporaryDirectory(prefix="test-window-dashboard-") as tmp, sync_playwright() as playwright:
        temp=Path(tmp); browser=playwright.chromium.launch(executable_path=chrome, headless=True, args=["--no-sandbox"])
        page=browser.new_page(viewport={"width":1280,"height":900})
        page.on("pageerror",lambda error:errors.append(str(error)))
        page.on("request",lambda req:requests.append(req.url) if req.url.startswith(("http:","https:")) else None)
        page.goto((ROOT/"docs/local-test-window-comparison.html").as_uri())
        expect(page.locator("#notice")).to_contain_text("No result selected")
        expect(page.locator("#result")).to_be_hidden()
        cases.append("initial view cannot imply observations")
        def load(file,label):
            # Reset the previous file to allow re-selecting a path on repeated tests.
            if page.locator("#clear").is_enabled(): page.locator("#clear").click()
            page.locator("#file").set_input_files(str(file))
            expect(page.locator("#notice")).to_contain_text(label,timeout=12000)
        load(source["ready"],"Observed comparison with exclusions")
        expect(page.locator("#timing-metrics")).to_contain_text("2 / 3")
        expect(page.locator("#known-metrics")).to_contain_text("1 / 60")
        expect(page.locator("#known-metrics")).to_contain_text("0 / 60")
        expect(page.locator("#matched-body button")).to_have_count(3)
        page.screenshot(path=str(receipts/"desktop.png"),full_page=True)
        cases.append("controlled saved result displays exact 2/3 timing eligibility and both known-record denominators")
        page.locator("#timing-filter").select_option("slower_candidate")
        expect(page.locator("#matched-body button")).to_have_count(1)
        page.locator("#matched-body button").click()
        expect(page.locator("#detail-heading")).to_have_text("Selected identity: slow")
        expect(page.locator("#row-status")).to_contain_text("p50 change 20 s · p95 change 20 s")
        expect(page.locator("#detail-sides")).to_contain_text("Positive passing samples")
        expect(page.locator("#duration-plot [role=img]")).to_have_attribute("aria-label",re.compile("Earlier minimum 1, p50 10, maximum 20 seconds; Later minimum 21, p50 30, maximum 40 seconds"))
        page.screenshot(path=str(receipts/"drilldown.png"),full_page=True)
        cases.append("timing filter and exact range/value drill-down")
        page.locator("#timing-filter").select_option("all");page.locator("#search").fill("alternation")
        expect(page.locator("#matched-body button")).to_have_count(1)
        page.locator("#matched-body button").click();expect(page.locator("#row-status")).to_contain_text("Evidence gap")
        expect(page.locator("#detail-sides")).to_contain_text("Known adverse / known records")
        cases.append("identity search and evidence-gap drill-down")
        load(source["one"],"Observed comparison with exclusions")
        expect(page.locator("#one-body button")).to_have_count(2)
        page.locator("#side-filter").select_option("baseline_only")
        expect(page.locator("#one-body button")).to_have_count(1)
        page.locator("#one-body button").click()
        expect(page.locator("#detail-sides")).to_contain_text("No corresponding identity observed")
        expect(page.locator("#row-status")).to_contain_text("baseline only")
        cases.append("one-sided cohort filtering and absent-side drill-down without deletion inference")
        load(source["sparse"],"Timing evidence unavailable")
        expect(page.locator("#timing-metrics")).to_contain_text("0 / 6")
        page.locator("#search").fill("test_subject")
        expect(page.locator("#matched-body button")).to_have_count(1)
        page.locator("#matched-body button").click();expect(page.locator("#row-status")).to_contain_text("Evidence gap")
        expect(page.locator("#detail-sides")).to_contain_text("missing")
        cases.append("actual native sparse pytest comparison shows zero eligible timing denominator, identity evidence gap")
        load(source["blocked"],"Window comparison blocked")
        expect(page.locator("#known-metrics")).to_contain_text("Unavailable")
        expect(page.locator("#matched-body")).to_contain_text("withheld")
        expect(page.locator("#details")).to_be_hidden()
        cases.append("actual native partial-report window retains block and no zero known outcomes")
        load(source["rejected"],"Comparator rejected this input")
        expect(page.locator("#result")).to_be_hidden()
        cases.append("source comparator input rejection is distinct from observed comparison")
        load(source["limited"],"Observed comparison with exclusions")
        expect(page.locator("#matched-note")).to_contain_text("2 omitted by export display limit")
        expect(page.locator("#timing-metrics")).to_contain_text("2 / 3")
        cases.append("export display truncation shows exact overall denominator and omission count")
        base=source["ready"].read_text();d=json.loads(base);d['summary']['slower_candidates']+=1
        bad=temp/"bad-denominator.json";bad.write_text(json.dumps(d));load(bad,"Unable to display a consistent comparison JSON result")
        expect(page.locator("#result")).to_be_hidden()
        d=json.loads(base);d['matched_tests'][0]['timing']['p50_delta_seconds']='999'
        bad=temp/"bad-delta.json";bad.write_text(json.dumps(d));load(bad,"Unable to display a consistent comparison JSON result")
        expect(page.locator("#result")).to_be_hidden()
        bad=temp/"duplicate-key.json";bad.write_text(base.replace('"schema":','"schema":"wrong", "schema":',1));load(bad,"Unable to display a consistent comparison JSON result")
        expect(page.locator("#result")).to_be_hidden()
        cases.append("tampered cohort arithmetic, timing delta, duplicate JSON keys rejected")
        page.set_viewport_size({"width":390,"height":844});load(source["ready"],"Observed comparison with exclusions")
        assert page.evaluate("document.documentElement.scrollWidth <= window.innerWidth")
        page.screenshot(path=str(receipts/"mobile.png"),full_page=True)
        cases.append("mobile layout has no document overflow")
        page.locator("#clear").click();expect(page.locator("#notice")).to_have_text("No result selected.");expect(page.locator("#result")).to_be_hidden()
        cases.append("clear removes loaded result")
        assert not errors,errors
        assert not requests,requests
        receipt={"browser_version":browser.version,"checks":cases,"page_errors":errors,"external_requests":requests}
        (receipts/"acceptance.json").write_text(json.dumps(receipt,indent=2)+"\n")
        print(json.dumps(receipt,indent=2));browser.close()

if __name__=='__main__':
    main()
