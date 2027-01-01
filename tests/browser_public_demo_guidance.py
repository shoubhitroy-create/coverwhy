"""Real local Chromium checks for ordinary source-only coverage-page guidance."""
from __future__ import annotations

import hashlib
import json
import os
from pathlib import Path
import shutil
import tempfile
import unittest

from playwright.sync_api import expect, sync_playwright

ROOT=Path(__file__).resolve().parents[1]
FIXTURE=ROOT/'tests'/'public-demo-guidance'
NATIVE=ROOT/'tests'/'service-native'/'out'/'base'/'py'/'junit-a.xml'


class CoveragePageGuidance(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.pw=sync_playwright().start()
        cls.addClassCleanup(cls.pw.stop)
        executable=os.environ.get('COVERWHY_CHROME')
        cls.browser=cls.pw.chromium.launch(**({'executable_path':executable,'args':['--no-sandbox']}
                                        if executable else {'channel':'chrome'}))
        cls.addClassCleanup(cls.browser.close)

    def fresh(self):
        self.page=self.browser.new_page(viewport={'width':360,'height':800},accept_downloads=True)
        self.addCleanup(self.page.close)
        self.page.set_default_timeout(5000)
        requests=[];errors=[]
        self.page.on('request',lambda req:requests.append(req.url))
        self.page.on('pageerror',lambda err:errors.append(str(err)))
        self.page.route('http://**',lambda route:route.abort());self.page.route('https://**',lambda route:route.abort())
        self.url=(ROOT/'docs'/'index.html').resolve().as_uri()
        self.page.goto(self.url)
        self.addCleanup(self.assert_local,requests,errors,self.url)

    def assert_local(self,requests,errors,url):
        self.assertEqual(requests,[url]);self.assertFalse(errors)

    def drop(self,selector,paths):
        # Actual browser DOM file-drop handler with owned local fixture bytes,
        # not a claim of OS/native desktop drag automation.
        files=[{'name':p.name,'data':list(p.read_bytes())} for p in paths]
        self.page.locator(selector).evaluate("""(zone, files)=>{
          const transfer=new DataTransfer();
          for(const f of files)transfer.items.add(new File([new Uint8Array(f.data)], f.name));
          zone.dispatchEvent(new DragEvent('drop',{dataTransfer:transfer,bubbles:true,cancelable:true}));
        }""",files)

    def coverage(self):
        self.page.locator('input[name=mode][value=coverage]').check()

    def pair(self,left,right):
        self.coverage()
        self.page.locator('#base').set_input_files(left)
        self.page.locator('#head').set_input_files(right)
        expect(self.page.locator("#kind")).to_contain_text("YOUR REPORTS")
        expect(self.page.locator("#report")).to_be_visible()

    def test_multiple_coverage_wrong_slot_drop_manual_redirect_and_single_control(self):
        self.fresh()
        self.drop('#z-one',[FIXTURE/'previous.info',FIXTURE/'current.info'])
        expect(self.page.locator("#t-err")).to_contain_text("these are coverage reports")
        offer=self.page.locator('#t-switch')
        self.assertTrue(offer.is_visible())
        self.assertIn('Compare your own reports',offer.inner_text())
        offer.focus();self.page.keyboard.press('Enter')
        self.assertFalse(self.page.locator('#coverage-view').evaluate('e=>e.hidden'))
        self.assertEqual(self.page.evaluate('document.activeElement.id'),'yours')
        # The reports are not automatically assigned from filename order.
        self.assertIn('Drop a report here',self.page.locator('#base-hint').inner_text())
        self.assertIn('Drop a report here',self.page.locator('#head-hint').inner_text())
        self.page.locator('input[name=mode][value=one]').check()
        self.page.locator('#f-one').set_input_files(str(FIXTURE/'previous.info'))
        expect(self.page.locator("#t-err")).to_contain_text("this is a coverage report")
        self.assertEqual(self.page.locator('#t-switch').inner_text(),'Open it as a coverage report')
        # A mixed selection is not classified as all-coverage and must retain
        # existing parsing/partial-evidence guidance, not automatic navigation.
        self.page.locator('#f-one').set_input_files([str(FIXTURE/'previous.info'),str(NATIVE)])
        expect(self.page.locator("#t-err")).not_to_contain_text("Reading reports")
        expect(self.page.locator("#t-switch")).to_be_hidden()
        self.assertFalse(self.page.locator('#t-switch').is_visible())
        self.assertNotIn('these are coverage reports',self.page.locator('#t-err').inner_text())

    def test_byte_identical_selection_note_and_reset(self):
        self.fresh()
        with tempfile.TemporaryDirectory() as raw:
            copy=Path(raw)/'different-name.json';shutil.copyfile(FIXTURE/'previous.json',copy)
            self.assertEqual(copy.read_bytes(),(FIXTURE/'previous.json').read_bytes())
            self.pair(FIXTURE/'previous.json',copy)
            note=self.page.locator('#notes')
            self.assertTrue(note.is_visible());self.assertIn('identical byte for byte',note.inner_text())
            self.assertIn('do not establish separate executions',note.inner_text())
            # Exported local HTML also carries the selected-byte caution.
            with self.page.expect_download() as info:self.page.locator('#save-html').click()
            exported=info.value.path().read_text()
            self.assertIn('identical byte for byte',exported)
            self.page.locator('#head').set_input_files(str(FIXTURE/'current.json'))
            expect(self.page.locator("#head-hint")).to_contain_text("current.json")
            expect(self.page.locator("#report")).to_be_visible()
            expect(note).to_be_hidden()
            self.assertFalse(note.is_visible())
            self.page.locator('#demo').click()
            self.assertNotIn('identical byte for byte',self.page.locator('#notes').text_content())

    def test_missing_packages_clover_guidance_preserves_rejection(self):
        for name in ('clover.xml','non-clover.xml'):
            with self.subTest(name=name):
                # New local page context for each unsupported format.
                self.fresh();self.coverage()
                self.page.locator('#base').set_input_files(str(FIXTURE/name))
                self.page.locator('#head').set_input_files(str(FIXTURE/name))
                expect(self.page.locator("#err")).to_contain_text("lcov.info")
                msg=self.page.locator('#err').inner_text()
                self.assertIn('no <packages> element',msg)
                self.assertIn('Clover XML is not supported',msg)
                self.assertIn('For Jest or Vitest',msg)
                self.assertFalse(self.page.locator('#report').is_visible())

    def test_native_branch_only_change_qualified_without_changing_diagnosis(self):
        self.fresh()
        reports=[json.loads((FIXTURE/p).read_bytes()) for p in ('previous.json','current.json')]
        exact=[(a['totals']['covered_lines'],a['totals']['num_statements'],a['totals']['covered_branches'],a['totals']['num_branches']) for a in reports]
        self.assertEqual(exact,[(4,4,2,2),(4,4,1,2)])
        self.pair(FIXTURE/'previous.json',FIXTURE/'current.json')
        shown=self.page.locator('#headline').inner_text()
        self.assertIn('Coverage counts did not change (100%)',shown)
        self.assertIn('Executable-line coverage only; branch coverage is not compared.',shown)
        self.assertIn(shown,self.page.locator('#sr-status').inner_text())
        # Machine-readable shared diagnosis remains unchanged.
        self.assertEqual(self.page.evaluate('diagnose(state.lastReport).headline'),'Coverage counts did not change (100%).')
        self.assertIn('Covered executable lines: 4 -> 4',self.page.locator('#facts').inner_text())
        self.assertIn('Branch coverage is not counted',self.page.locator('#limits').text_content())
        with self.page.expect_download() as info:self.page.locator('#save-html').click()
        self.assertIn('Executable-line coverage only; branch coverage is not compared.',info.value.path().read_text())
        # Combined mode presentation must also qualify coverage-only scope.
        self.page.locator('input[name=mode][value=both]').check()
        self.page.locator('#f-cold').set_input_files(str(FIXTURE/'previous.json'))
        self.page.locator('#f-cnew').set_input_files(str(FIXTURE/'current.json'))
        expect(self.page.locator("#t-report")).to_be_visible()
        expect(self.page.locator("#t-headline")).to_contain_text("branch coverage is not compared")
        self.assertIn('Executable-line coverage only; branch coverage is not compared.',self.page.locator('#t-headline').inner_text())
        self.page.locator('#p-failures').click()
        self.assertNotIn('branch coverage is not compared',self.page.locator('#t-headline').inner_text())


if __name__=='__main__':unittest.main(verbosity=2)
