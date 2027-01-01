"""Replay the offline trajectory view against fresh saved native/controlled results.

Generate the fixture result files with the source-only comparator and explicit
local analytics windows; this browser harness runs no project commands/network.
"""
from __future__ import annotations

import argparse
import copy
import json
import os
import tempfile
from pathlib import Path

from playwright.sync_api import expect, sync_playwright

ROOT = Path(__file__).resolve().parents[1]


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--fixtures", required=True, type=Path)
    parser.add_argument("--receipts", required=True, type=Path)
    args = parser.parse_args()
    args.receipts.mkdir(parents=True, exist_ok=True)
    completed = []
    errors = []
    external = []
    with tempfile.TemporaryDirectory(prefix="cw-trajectory-browser-") as tmp, sync_playwright() as playwright:
        browser = playwright.chromium.launch(executable_path=os.environ.get("COVERWHY_CHROME"),
                                             headless=True, args=["--no-sandbox"])
        page = browser.new_page(viewport={"width":1280,"height":900})
        page.on("pageerror",lambda error:errors.append(str(error)))
        page.on("request",lambda req:external.append(req.url) if req.url.startswith(("http:","https:")) else None)
        page.goto((ROOT/"docs/local-test-window-comparison.html").as_uri())

        def load(label, message="Observed comparison with exclusions"):
            f=args.fixtures/(label+".stdout")
            if page.locator("#clear").is_enabled():
                page.locator("#clear").click()
            page.locator("#file").set_input_files(str(f))
            expect(page.locator("#notice")).to_contain_text(message,timeout=12000)

        def select_subject():
            page.locator("#search").fill("subject")
            expect(page.locator("#matched-body button")).to_have_count(1)
            page.locator("#matched-body button").click()
            expect(page.locator("#row-status")).to_contain_text("Evidence gap")

        def assert_trajectory(old,new):
            cards=page.locator("#outcome-trajectory .trajectory-grid")
            expect(cards).to_have_count(2)
            assert cards.nth(0).locator("li strong").all_text_contents()==old
            assert cards.nth(1).locator("li strong").all_text_contents()==new

        for language in ("pytest","node"):
            load(language+"-trajectory-result")
            expect(page.locator("#timing-metrics")).to_contain_text("1 / 2")
            expect(page.locator("#known-metrics")).to_contain_text("1 / 6")
            expect(page.locator("#known-metrics")).to_contain_text("0 / 4")
            expect(page.locator("#one-body button")).to_have_count(1)
            select_subject()
            assert_trajectory(["passed","failure","passed"],["Missing record","skipped","passed"])
            expect(page.locator("#identity-info")).to_contain_text("Explicit file label omitted")
            expect(page.locator("#detail-sides")).to_contain_text("3")
            expect(page.locator("#outcome-trajectory")).to_contain_text("No individual timing or verified chronology")
            page.screenshot(path=str(args.receipts/(language+"-native-trajectory.png")),full_page=True)
            completed.append(language+" native ordered P/F/P vs missing/skipped/P, unchanged eligibility and known counts")
            page.locator("#search").fill("extra")
            expect(page.locator("#details")).to_be_hidden()
            expect(page.locator("#outcome-trajectory")).to_be_empty()
            page.locator("#one-body button").click()
            expect(page.locator("#outcome-trajectory")).to_contain_text("no slot trajectory inferred")
            expect(page.locator("#outcome-trajectory .trajectory-grid")).to_have_count(1)
            expect(page.locator("#outcome-trajectory .trajectory-grid li strong")).to_have_text(["passed","passed","passed"])
            completed.append(language+" filtered navigation and only observed side for new label")

        load("node-old-result")
        select_subject()
        expect(page.locator("#outcome-trajectory")).to_contain_text("order cannot be inferred from counts")
        raw=json.loads((args.fixtures/"node-old-result.stdout").read_text())
        file=next(x for x in raw["matched_tests"] if x["identity"]["name"]=="subject")["identity"]["file"]
        assert file and file not in page.locator("body").inner_text()
        expect(page.locator("#identity-info")).not_to_contain_text(file)
        page.get_by_role("button",name="Reveal report file label").click()
        expect(page.locator("#identity-info")).to_contain_text(file)
        page.locator("#clear").click()
        assert file not in page.locator("body").text_content()
        expect(page.locator("#details")).to_be_hidden()
        completed.append("old result stays compatible; no invented order; report path revealed only on action and cleared")

        load("controlled-trajectory-result")
        select_subject()
        assert_trajectory(["passed","failure","Duplicate of slot 1","Retry-marked: unknown","Missing record"],
                          ["unknown","skipped","passed"])
        expect(page.locator("#row-status")).to_contain_text("Evidence gap")
        completed.append("controlled duplicate, retry unknown and unknown state labels preserve exact native-parser meaning")

        load("controlled-redacted-duplicate-labels")
        page.locator("#search").fill("same")
        expect(page.locator("#matched-body button")).to_have_count(2)
        expect(page.locator("#one-body button")).to_have_count(2)
        keys=page.locator("#matched-body button, #one-body button").evaluate_all("(els)=>els.map(e=>e.getAttribute('aria-label'))")
        assert len(set(keys))==4
        page.locator("#matched-body button").first.click()
        expect(page.locator("#identity-info")).to_contain_text("Comparison identity (local only)")
        assert "/sensitive/private/file" not in page.locator("body").text_content()
        completed.append("redacted same-display labels retain separate comparison-local identities and no explicit file labels")

        load("controlled-trajectory-blocked","Window comparison blocked")
        expect(page.locator("#matched-body")).to_contain_text("withheld")
        expect(page.locator("#known-metrics")).to_contain_text("Unavailable")
        expect(page.locator("#details")).to_be_hidden()
        completed.append("blocked report slots cannot acquire a per-test trajectory")

        original=json.loads((args.fixtures/"controlled-trajectory-result.stdout").read_text())
        mutations=[]
        def subject(report):
            return next(x for x in report["matched_tests"] if x["identity"]["name"]=="subject")
        d=copy.deepcopy(original)
        subject(d)["baseline"]["states_in_supplied_run_order"][0]="failure"
        mutations.append(d)
        # Same counts, wrong run slot: duplicate moves into an observed slot.
        d=copy.deepcopy(original)
        seq=subject(d)["baseline"]["states_in_supplied_run_order"]
        seq[1],seq[2]=seq[2],seq[1]
        mutations.append(d)
        # Same general retry count but different raw outcome (not an ordinary pass).
        d=copy.deepcopy(original)
        subject(d)["baseline"]["states_in_supplied_run_order"][3]="retry:passed"
        mutations.append(d)
        d=copy.deepcopy(original)
        subject(d)["baseline"]["states_in_supplied_run_order"].pop()
        mutations.append(d)
        d=copy.deepcopy(original)
        d["matched_tests"][0]["comparison_identity_slot"]=d["matched_tests"][1]["comparison_identity_slot"]
        mutations.append(d)
        d=copy.deepcopy(original)
        subject(d)["identity"]["file"]="/unexpected/private/file"
        mutations.append(d)
        for i,d in enumerate(mutations):
            f=Path(tmp)/f"tampered-{i}.json"
            f.write_text(json.dumps(d))
            page.locator("#file").set_input_files(str(f))
            expect(page.locator("#notice")).to_contain_text("Unable to display a consistent comparison JSON result")
            expect(page.locator("#result")).to_be_hidden()
            expect(page.locator("#outcome-trajectory")).to_be_empty()
        completed.append("six malformed trajectory/count/duplicate-slot/retry/identity/disclosure inputs refused")

        page.set_viewport_size({"width":390,"height":844})
        load("controlled-trajectory-result")
        select_subject()
        assert page.evaluate("document.documentElement.scrollWidth <= window.innerWidth")
        page.screenshot(path=str(args.receipts/"mobile-trajectory.png"),full_page=True)
        completed.append("mobile trajectory and wrapped readable slot cards without document overflow")
        page.locator("#clear").click()
        expect(page.locator("#outcome-trajectory")).to_be_empty()
        expect(page.locator("#result")).to_be_hidden()
        assert not errors,errors
        assert not external,external
        receipt={"browser_version":browser.version,"checks":completed,"page_errors":errors,"external_requests":external}
        (args.receipts/"acceptance.json").write_text(json.dumps(receipt,indent=2)+"\n")
        print(json.dumps(receipt,indent=2))
        browser.close()


if __name__=="__main__":
    main()
