"""Explicitly selected source overlay availability in real native run/file disclosures."""
from __future__ import annotations

import hashlib
import json
import os
from pathlib import Path
import re
import subprocess
import sys
import unittest
from unittest import mock

import test_service_native_fixtures as native

ROOT=Path(__file__).resolve().parent
FILE='py/shop/pricing.py'


class NativeOverlayDiscovery(native.Case):
    def invoke(self,module,*args):
        result=subprocess.run([sys.executable,'-m',module,*map(str,args)],cwd=self.dir,
            env={**os.environ,'PYTHONPATH':str(ROOT),'PYTHONDONTWRITEBYTECODE':'1'},
            capture_output=True,timeout=60)
        self.assertEqual(result.returncode,0,result.stderr.decode())
        return result.stdout

    def test_explicit_attachments_mark_only_selected_run_and_file(self):
        self.assertFalse(native.oracle.checksum_problems(native.FIXTURES))
        db=self.dir/'history.sqlite';trend=self.dir/'trend.json'
        self.invoke('coverwhy_history','init','--db',db)
        context=['--project','own-discovery','--branch','main','--scope','unit']
        details=[];overlays=[];counts={}
        for index,run in enumerate(('base','head'),1):
            report=native.FIXTURES/'out'/run/'py/coverage.json'
            with mock.patch.object(native,'ROOT',ROOT):
                policy=self.check(run,{'unit':('coverage-py',[f'{run}/py/coverage.json'])},project={'min':'1'})
            self.assertEqual(policy[0],0)
            src=self.dir/f'check-{index}'/FILE
            snapshot=json.loads(policy[2].read_text())['flags']['unit']['files'][FILE]
            self.assertEqual(snapshot['sha'],hashlib.sha256(src.read_bytes()).hexdigest())
            self.assertEqual(snapshot['sha'],snapshot['measured'])
            measured,units=native.oracle.read_report(report,'coverage-py')
            cells=measured[FILE]['lines'];counts[run]=(sum(cells.values()),len(cells))
            self.invoke('coverwhy_history','record','--db',db,*context,'--run-id',run,
                '--commit',native.COMMITS[run],'--observed-at',f'2026-01-0{index}T00:00:00Z',
                '--coverage',report,'--format','coverage-py','--complete','--ci-state','passed')
            details += ['--detail','own-discovery','main','unit','-',run,'unit',policy[2]]
            overlays += [['--source-overlay','own-discovery','main','unit','-',run,FILE,src]]
        self.assertEqual(counts,{'base':(16,19),'head':(24,27)})
        trend.write_bytes(self.invoke('coverwhy_history','trend','--db',db,*context))
        args=['--series','own-discovery','main','unit','-',trend,*details,'--show-labels']
        pages={}
        for label,selected in [('default',[]),('head',overlays[1]),('both',overlays[0]+overlays[1])]:
            path=self.dir/f'{label}.html';self.invoke('coverwhy_team_dashboard',*args,*selected,'--output',path)
            pages[label]=path
        def summaries(label,kind):
            return re.findall(fr'<details class="drill-{kind}"[^>]*><summary>(.*?)</summary>',pages[label].read_text(),re.S)
        default_runs=summaries('default','run');default_files=summaries('default','file')
        self.assertEqual(len(default_runs),2);self.assertEqual(len(default_files),4)
        self.assertFalse(any('selected source overlay' in s.lower() for s in default_runs+default_files))
        self.assertNotIn('source-overlay-table',pages['default'].read_text())
        head_runs=summaries('head','run');head_files=summaries('head','file')
        self.assertEqual(head_runs,[default_runs[0],default_runs[1]+'; 1 selected source overlay'])
        self.assertEqual(head_files,[*default_files[:3],default_files[3]+'; selected source overlay'])
        both_runs=summaries('both','run');both_files=summaries('both','file')
        self.assertEqual(both_runs,[r+'; 1 selected source overlay' for r in default_runs])
        self.assertEqual(both_files,[s+('; selected source overlay' if i in (1,3) else '') for i,s in enumerate(default_files)])
        self.assertEqual(pages['head'].read_text().count('class="source-overlay-table"'),1)
        self.assertEqual(pages['both'].read_text().count('class="source-overlay-table"'),2)
        print(json.dumps({'native_counts':counts,'selected_head_runs':head_runs,'selected_head_files':head_files}),flush=True)
        executable=os.environ.get('COVERWHY_OVERLAY_DISCOVERY_BROWSER')
        if not executable:return
        from playwright.sync_api import sync_playwright
        with sync_playwright() as pw:
            browser=pw.chromium.launch(executable_path=executable,args=['--no-sandbox'])
            try:
                for width in (320,1100):
                    view=browser.new_page(viewport={'width':width,'height':720});requests=[];errors=[]
                    view.on('request',lambda r:requests.append(r.url));view.on('pageerror',lambda e:errors.append(str(e)))
                    view.route('http://**',lambda route:route.abort());view.route('https://**',lambda route:route.abort())
                    view.goto(pages['head'].as_uri())
                    for css in ('drill-repo','drill-branch','drill-scope'):
                        s=view.locator(f'details.{css} > summary').first;s.focus();view.keyboard.press('Enter')
                    runs=view.locator('details.drill-run > summary')
                    self.assertEqual(runs.count(),2)
                    self.assertNotIn('selected source overlay',runs.first.inner_text())
                    marked=runs.filter(has_text='1 selected source overlay')
                    self.assertEqual(marked.count(),1);self.assertTrue(marked.is_visible())
                    marked.focus();self.assertTrue(marked.evaluate('e=>e===document.activeElement'));view.keyboard.press('Enter')
                    selected=marked.locator('..').locator('details.drill-file > summary').filter(has_text='selected source overlay')
                    self.assertEqual(selected.count(),1);self.assertTrue(selected.is_visible())
                    self.assertIn(FILE,selected.inner_text())
                    selected.focus();self.assertTrue(selected.evaluate('e=>e===document.activeElement'));view.keyboard.press('Enter')
                    overlay=selected.locator('..').locator('details.drill-source > summary')
                    overlay.focus();view.keyboard.press('Enter')
                    self.assertTrue(view.locator('.source-overlay-table').is_visible())
                    self.assertLessEqual(view.evaluate('document.documentElement.scrollWidth'),width)
                    self.assertEqual(requests,[pages['head'].as_uri()]);self.assertFalse(errors)
                    print(json.dumps({'viewport':width,'marked_run':marked.inner_text(),'marked_file':selected.inner_text(),'requests':len(requests),'errors':len(errors)}),flush=True)
                    view.close()
            finally:browser.close()


if __name__=='__main__':unittest.main()
