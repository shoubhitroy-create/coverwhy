"""Measured-miss navigation over own larger native Coverage.py fixture.

Fixture captured with local Coverage.py 7.18.0, using in its own directory:
    python -m coverage run --source=own_source run_selected.py
    python -m coverage json -o coverage.json
No runtime coverage producer dependency is required to replay the saved report.
"""
from __future__ import annotations

import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import tempfile
import unittest
from xml.etree import ElementTree as ET

import coverwhy_team_drilldown as detail

ROOT=Path(__file__).resolve().parent
FIXTURE=ROOT/'tests'/'source-overlay-navigation'
SOURCE_SHA='12defd5911bc6e78e2f27ed7437646967c733933ed44903ba8cea53d3e1ab941'
REPORT_SHA='be09702c9e7d7907caf85216acddbec477b72d9274aa06f93955e236fca2f3ed'


class NavigationSemantics(unittest.TestCase):
    def test_no_measured_misses_and_distinct_local_indices(self):
        clean=detail.source_overlay(['covered','unknown'],{1:True},'one','source-overlay-1-1-1')
        self.assertIn('1 covered; 0 measured uncovered; 1 not in measured report (unknown)',clean)
        self.assertIn('No measured uncovered lines in this saved report',clean)
        self.assertNotIn('Jump to',clean)
        a=detail.source_overlay(['miss','unknown'],{1:False},'one','source-overlay-1-1-1')
        b=detail.source_overlay(['miss','unknown'],{1:False},'two','source-overlay-2-1-1')
        for page,prefix in ((a,'source-overlay-1-1-1'),(b,'source-overlay-2-1-1')):
            self.assertIn(f'href="#{prefix}-line-1"',page)
            self.assertIn(f'id="{prefix}-line-1"',page)
            self.assertIn(f'href="#{prefix}-uncovered-index"',page)
            self.assertNotIn(f'href="#{prefix}-line-2"',page)
            self.assertEqual(page.count('data-line='),2)


class ActualNativeNavigation(unittest.TestCase):
    def setUp(self):
        temp=tempfile.TemporaryDirectory();self.addCleanup(temp.cleanup);self.dir=Path(temp.name).resolve()
        self.env={**os.environ,'PYTHONPATH':str(ROOT),'PYTHONDONTWRITEBYTECODE':'1'}
    def call(self,module,*args):
        result=subprocess.run([sys.executable,'-m',module,*map(str,args)],cwd=self.dir,env=self.env,
                              capture_output=True,timeout=60)
        self.assertEqual(result.returncode,0,result.stderr.decode());return result.stdout
    def test_native_large_overlay_exact_uncovered_navigation(self):
        source=self.dir/'own_source.py';report=self.dir/'coverage.json'
        shutil.copyfile(FIXTURE/source.name,source);shutil.copyfile(FIXTURE/report.name,report)
        self.assertEqual(hashlib.sha256(source.read_bytes()).hexdigest(),SOURCE_SHA)
        self.assertEqual(hashlib.sha256(report.read_bytes()).hexdigest(),REPORT_SHA)
        native=json.loads(report.read_text());self.assertEqual(native['meta']['version'],'7.18.0')
        recorded=native['files'][source.name];covered=set(recorded['executed_lines']);missed=set(recorded['missing_lines'])
        lines=source.read_text().splitlines();unknown=set(range(1,len(lines)+1))-covered-missed
        self.assertEqual((len(lines),len(covered),len(missed),len(unknown),max(missed)),(151,60,30,61,151))
        cfg=self.dir/'coverwhy.json';cfg.write_text(json.dumps({'schema_version':1,'flags':{'unit':{'format':'coverage-py','reports':['coverage.json']}},'project':{'min':'1'}}))
        commit='a'*40;snapshot=self.dir/'snapshot.json';db=self.dir/'history.sqlite';trend=self.dir/'trend.json';out=self.dir/'dashboard.html'
        self.call('coverwhy_policy','--config',cfg,'--commit',commit,'--save-snapshot',snapshot,'--json')
        snap=json.loads(snapshot.read_text())['flags']['unit']['files'][source.name]
        self.assertEqual(snap['sha'],SOURCE_SHA);self.assertEqual(snap['measured'],SOURCE_SHA)
        self.call('coverwhy_history','init','--db',db);ctx=['--project','navigation','--branch','main','--scope','unit']
        self.call('coverwhy_history','record','--db',db,*ctx,'--run-id','run1','--commit',commit,'--observed-at','2026-01-01T00:00:00Z','--coverage',report,'--format','coverage-py','--complete','--ci-state','passed')
        trend.write_bytes(self.call('coverwhy_history','trend','--db',db,*ctx))
        self.call('coverwhy_team_dashboard','--series','navigation','main','unit','-',trend,'--detail','navigation','main','unit','-','run1','unit',snapshot,'--source-overlay','navigation','main','unit','-','run1',source.name,source,'--show-labels','--output',out)
        html=out.read_text();self.assertIn('60 covered; 30 measured uncovered; 61 not in measured report (unknown)',html)
        nav,=re.findall(r'<nav id="source-overlay-[^"]+-uncovered-index"[^>]*>.*?</nav>',html,re.S)
        parsed=ET.fromstring(nav);links=parsed.findall('.//a');prefix=parsed.attrib['id'].removesuffix('-uncovered-index')
        self.assertEqual([int(link.text.rsplit(' ',1)[1]) for link in links],sorted(missed))
        self.assertEqual([link.attrib['href'] for link in links],[f'#{prefix}-line-{n}' for n in sorted(missed)])
        table,=re.findall(r'<table class="source-overlay-table">.*?</table>',html,re.S)
        rows=ET.fromstring(table).findall('tbody/tr');self.assertEqual(len(rows),len(lines))
        for number,(row,line) in enumerate(zip(rows,lines),1):
            self.assertEqual(row.attrib['data-line'],str(number));self.assertEqual(row.find('th').text,str(number))
            cells=row.findall('td');self.assertEqual(cells[1].find('code').text or '',line)
            intended='Covered' if number in covered else 'Measured uncovered' if number in missed else 'Not in measured report (unknown)'
            self.assertEqual(cells[0].text,intended)
            self.assertEqual(row.get('id'),f'{prefix}-line-{number}' if number in missed else None)
            if number in missed:
                self.assertEqual(cells[1].find('a').get('href'),f'#{prefix}-uncovered-index')
            else:self.assertIsNone(cells[1].find('a'))
        self.assertEqual(len(set(row.get('id') for row in rows if row.get('id'))),len(missed))
        print(json.dumps({'native_source_lines':len(lines),'covered':len(covered),'measured_uncovered':len(missed),
                          'unknown':len(unknown),'jump_targets':len(links),'last_miss':max(missed)}),flush=True)
        executable=os.environ.get('COVERWHY_SOURCE_NAV_BROWSER')
        if not executable:return
        from playwright.sync_api import sync_playwright
        with sync_playwright() as pw:
            browser=pw.chromium.launch(executable_path=executable,args=['--no-sandbox'])
            try:
                for width in (320,1100):
                    page=browser.new_page(viewport={'width':width,'height':720});requests=[];errors=[]
                    page.on('request',lambda r:requests.append(r.url));page.on('pageerror',lambda e:errors.append(str(e)))
                    page.route('http://**',lambda route:route.abort());page.route('https://**',lambda route:route.abort())
                    page.goto(out.as_uri())
                    for cls in ('drill-repo','drill-branch','drill-scope','drill-run','drill-file','drill-source','source-overlay-index'):
                        summary=page.locator(f'details.{cls} > summary').first
                        summary.focus();self.assertTrue(summary.evaluate('e=>e===document.activeElement'));page.keyboard.press('Enter')
                    index=page.get_by_role('navigation',name=re.compile('Measured uncovered line index',re.I))
                    target=index.get_by_role('link',name='Line 151',exact=True);target.focus();page.keyboard.press('Enter')
                    row=page.locator(f'#{prefix}-line-151');self.assertTrue(page.url.endswith(f'#{prefix}-line-151'))
                    self.assertTrue(row.evaluate('e=>e===document.activeElement'))
                    self.assertTrue(row.get_by_text('Measured uncovered',exact=True).is_visible())
                    self.assertTrue(page.locator(f'tr[data-line="{max(unknown)}"]').is_visible())
                    back=row.get_by_role('link',name='Back to measured uncovered index',exact=True);page.keyboard.press('Tab');self.assertTrue(back.evaluate('e=>e===document.activeElement'));page.keyboard.press('Enter')
                    self.assertTrue(page.url.endswith(f'#{prefix}-uncovered-index'))
                    self.assertTrue(index.evaluate('e=>e===document.activeElement'))
                    page.keyboard.press('Tab');self.assertTrue(index.get_by_role('link').first.evaluate('e=>e===document.activeElement'))
                    self.assertLessEqual(page.evaluate('document.documentElement.scrollWidth'),width)
                    self.assertEqual(page.locator('.source-overlay-table tbody tr').count(),151)
                    self.assertEqual(requests,[out.as_uri()]);self.assertFalse(errors)
                    print(json.dumps({'source_navigation_viewport':width,'requests':len(requests),'errors':len(errors)}),flush=True)
                    page.close()
            finally:browser.close()


if __name__=='__main__':unittest.main()
