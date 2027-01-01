"""Ordinary direct keyboard navigation to explicitly selected native source overlays."""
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
from xml.etree import ElementTree as ET

import test_service_native_fixtures as native

ROOT=Path(__file__).resolve().parent
FILE='py/shop/pricing.py'


class NativeOverlayShortcuts(native.Case):
    def invoke(self,module,*args):
        result=subprocess.run([sys.executable,'-m',module,*map(str,args)],cwd=self.dir,
            env={**os.environ,'PYTHONPATH':str(ROOT),'PYTHONDONTWRITEBYTECODE':'1'},
            capture_output=True,timeout=60)
        self.assertEqual(result.returncode,0,result.stderr.decode())
        return result.stdout

    def test_direct_shortcuts_select_exact_native_run_and_file(self):
        self.assertFalse(native.oracle.checksum_problems(native.FIXTURES))
        db=self.dir/'history.sqlite';trend=self.dir/'trend.json'
        self.invoke('coverwhy_history','init','--db',db)
        context=['--project','own-shortcuts','--branch','main','--scope','unit']
        details=[];overlays=[];counts={};sources={}
        for index,run in enumerate(('base','head'),1):
            report=native.FIXTURES/'out'/run/'py/coverage.json'
            with mock.patch.object(native,'ROOT',ROOT):
                policy=self.check(run,{'unit':('coverage-py',[f'{run}/py/coverage.json'])},project={'min':'1'})
            self.assertEqual(policy[0],0)
            source=self.dir/f'check-{index}'/FILE
            data=source.read_bytes();snap=json.loads(policy[2].read_text())['flags']['unit']['files'][FILE]
            self.assertEqual(snap['sha'],hashlib.sha256(data).hexdigest());self.assertEqual(snap['sha'],snap['measured'])
            sources[run]=data.decode().splitlines()
            measured,_=native.oracle.read_report(report,'coverage-py');cells=measured[FILE]['lines']
            counts[run]=(sum(cells.values()),len(cells))
            self.invoke('coverwhy_history','record','--db',db,*context,'--run-id',run,
                '--commit',native.COMMITS[run],'--observed-at',f'2026-01-0{index}T00:00:00Z',
                '--coverage',report,'--format','coverage-py','--complete','--ci-state','passed')
            details += ['--detail','own-shortcuts','main','unit','-',run,'unit',policy[2]]
            overlays += ['--source-overlay','own-shortcuts','main','unit','-',run,FILE,source]
        self.assertEqual(counts,{'base':(16,19),'head':(24,27)})
        trend.write_bytes(self.invoke('coverwhy_history','trend','--db',db,*context))
        args=['--series','own-shortcuts','main','unit','-',trend,*details,'--show-labels']
        default=self.dir/'default.html';output=self.dir/'both.html'
        self.invoke('coverwhy_team_dashboard',*args,'--output',default)
        self.invoke('coverwhy_team_dashboard',*args,*overlays,'--output',output)
        self.assertNotIn('source-overlay-shortcuts',default.read_text())
        self.assertNotIn('source-overlay-table',default.read_text())
        html=output.read_text()
        navs=re.findall(r'<nav class="source-overlay-shortcuts".*?</nav>',html,re.S)
        self.assertEqual(len(navs),1,"explicit overlays need one direct shortcut index")
        links=ET.fromstring(navs[0]).findall('.//a');self.assertEqual(len(links),2)
        targets={run:links[i].get('href') for i,run in enumerate(('base','head'))}
        self.assertEqual(len(set(targets.values())),2)
        for run,link in zip(('base','head'),links):
            self.assertIn(run,link.text);self.assertIn(FILE,link.text)
            self.assertIn('own-shortcuts',link.text);self.assertIn('main',link.text);self.assertIn('unit',link.text)
            self.assertEqual(html.count(f'id="{link.get("href")[1:]}"'),1)
        self.assertEqual(html.count('class="source-overlay-table"'),2)
        print(json.dumps({'native_counts':counts,'shortcut_targets':targets}),flush=True)
        executable=os.environ.get('COVERWHY_OVERLAY_SHORTCUT_BROWSER')
        if not executable:return
        from playwright.sync_api import sync_playwright
        with sync_playwright() as pw:
            browser=pw.chromium.launch(executable_path=executable,args=['--no-sandbox'])
            try:
                for width in (320,1100):
                    page=browser.new_page(viewport={'width':width,'height':720});reqs=[];errors=[]
                    page.on('request',lambda r:reqs.append(r.url));page.on('pageerror',lambda e:errors.append(str(e)))
                    page.route('http://**',lambda route:route.abort());page.route('https://**',lambda route:route.abort())
                    page.goto(output.as_uri())
                    nav=page.locator('nav.source-overlay-shortcuts')
                    self.assertTrue(nav.is_visible())
                    self.assertEqual(page.locator('details.drill-repo[open]').count(),0)
                    def jump(run):
                        link=nav.locator(f'a[href="{targets[run]}"]')
                        link.focus();self.assertTrue(link.evaluate('e=>e===document.activeElement'))
                        page.keyboard.press('Enter')
                        target=page.locator(targets[run])
                        self.assertTrue(target.is_visible())
                        self.assertTrue(target.evaluate('e=>e===document.activeElement'))
                        self.assertTrue(page.url.endswith(targets[run]))
                        table=target.locator('..').locator('table.source-overlay-table')
                        self.assertTrue(table.is_visible())
                        rows=table.locator('tbody tr');self.assertEqual(rows.count(),len(sources[run]))
                        self.assertEqual(rows.locator('code').all_text_contents(),sources[run])
                        self.assertIn(run,target.locator('xpath=ancestor::details[contains(@class,"drill-run")]/summary').inner_text())
                        return target
                    head=jump('head')
                    self.assertEqual(page.locator('details.drill-run[open]').count(),1)
                    head_run=head.locator('xpath=ancestor::details[contains(@class,"drill-run")]')
                    head_query=head_run.locator(':scope > .drill-controls input')
                    # Ordinary local file filter hides the selected file. A
                    # direct shortcut should restore precisely this run's filter.
                    head_query.fill('__init__.py')
                    self.assertFalse(head.is_visible())
                    old=jump('base')
                    old_run=old.locator('xpath=ancestor::details[contains(@class,"drill-run")]')
                    old_query=old_run.locator(':scope > .drill-controls input')
                    old_query.fill('pricing.py')
                    head=jump('head')
                    self.assertEqual(head_query.input_value(),'')
                    self.assertEqual(old_query.input_value(),'pricing.py')
                    self.assertLessEqual(page.evaluate('document.documentElement.scrollWidth'),width)
                    self.assertEqual(reqs,[output.as_uri()]);self.assertFalse(errors)
                    print(json.dumps({'viewport':width,'shortcut_focus':True,'targeted_filter_reset':True,
                                      'other_filter_retained':True,'requests':len(reqs),'errors':len(errors)}),flush=True)
                    page.close()
            finally:browser.close()


if __name__=='__main__':unittest.main()
