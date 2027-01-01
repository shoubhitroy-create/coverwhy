"""Ordinary explicitly selected source overlay over native coverage coordinates."""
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

import coverwhy_team_drilldown as detail
import test_service_native_fixtures as native

ROOT = Path(__file__).resolve().parent
FILE = 'py/shop/pricing.py'


class SourceLineTests(unittest.TestCase):
    def test_ordinary_line_endings_and_display_cap(self):
        self.assertEqual(detail.source_lines(b'first\r\n\r\n\tlast\r\n'), ['first', '', '\tlast'])
        self.assertEqual(detail.source_lines(b'one\nlast'), ['one', 'last'])
        self.assertEqual(detail.source_lines(b'one\n'), ['one'])
        for invalid in (b'one\rtwo', b'x\n' * (detail.MAX_SOURCE_LINES + 1)):
            with self.assertRaises(detail.SourceOverlayError):
                detail.source_lines(invalid)


class ActualNativeSourceOverlay(native.Case):
    def invoke(self, module, *args, expected=0):
        p = subprocess.run([sys.executable, '-m', module, *map(str,args)], cwd=self.dir,
                           env={**os.environ, 'PYTHONPATH':str(ROOT), 'PYTHONDONTWRITEBYTECODE':'1'},
                           capture_output=True, timeout=60)
        self.assertEqual(p.returncode,expected,p.stderr.decode())
        return p

    def test_actual_native_source_lines_match_saved_coordinates(self):
        self.assertFalse(native.oracle.checksum_problems(native.FIXTURES))
        report=native.FIXTURES/'out/base/py/coverage.json'
        with mock.patch.object(native,'ROOT',ROOT):
            policy=self.check('base',{'unit':('coverage-py',['base/py/coverage.json'])},project={'min':'1'})
        self.assertEqual(policy[0],0)
        source=self.dir/'check-1'/FILE
        snapshot=json.loads(policy[2].read_text())
        saved=snapshot['flags']['unit']['files'][FILE]
        self.assertEqual(saved['sha'],hashlib.sha256(source.read_bytes()).hexdigest())
        self.assertEqual(saved['sha'],saved['measured'])
        expected_lines=source.read_text().splitlines()
        measured,units=native.oracle.read_report(report,'coverage-py')
        cells=measured[FILE]['lines']
        self.assertEqual(len(cells),19)
        self.assertEqual(len(expected_lines),27)
        db=self.dir/'history.sqlite'
        context=['--project','own-overlay','--branch','main','--scope','unit']
        self.invoke('coverwhy_history','init','--db',db)
        self.invoke('coverwhy_history','record','--db',db,*context,'--run-id','run1','--commit',native.COMMITS['base'],
                    '--observed-at','2026-01-01T00:00:00Z','--coverage',report,'--format','coverage-py','--complete','--ci-state','passed')
        trend=self.dir/'trend.json';trend.write_bytes(self.invoke('coverwhy_history','trend','--db',db,*context).stdout)
        args=['--series','own-overlay','main','unit','-',trend,
              '--detail','own-overlay','main','unit','-','run1','unit',policy[2]]
        default=self.dir/'default.html';self.invoke('coverwhy_team_dashboard',*args,'--output',default)
        self.assertNotIn('source-overlay-table',default.read_text())
        overlay=['--source-overlay','own-overlay','main','unit','-','run1',FILE,source]
        output=self.dir/'overlay.html'
        self.invoke('coverwhy_team_dashboard',*args,*overlay,'--show-labels','--output',output)
        page=output.read_text()
        table,=re.findall(r'<table class="source-overlay-table">.*?</table>',page,re.S)
        parsed=ET.fromstring(table)
        rows=parsed.findall('tbody/tr');self.assertEqual(len(rows),len(expected_lines))
        observed={'Covered':0,'Measured uncovered':0,'Not in measured report (unknown)':0}
        for i,(row,expected) in enumerate(zip(rows,expected_lines),1):
            self.assertEqual(row.attrib['data-line'],str(i))
            self.assertEqual(row.find('th').text,str(i))
            status=row.findall('td')[0].text
            intended=('Covered' if cells[i] else 'Measured uncovered') if i in cells else 'Not in measured report (unknown)'
            self.assertEqual(status,intended)
            self.assertEqual(row.findall('td')[1].find('code').text or '',expected)
            observed[status]+=1
        self.assertEqual(observed,{'Covered':16,'Measured uncovered':3,'Not in measured report (unknown)':8})
        self.assertIn('matches both saved source and measurement digests',page)
        self.assertIn('not proof of execution',page)
        self.assertNotIn(str(source),page)
        # Ordinary mistaken source revision: don't display mismatched coordinates.
        different=self.dir/'different.py';different.write_bytes(source.read_bytes()+b'\n')
        rejected=self.dir/'mismatched.html'
        self.invoke('coverwhy_team_dashboard',*args,*overlay[:-1],different,'--show-labels','--output',rejected,expected=2)
        self.assertFalse(rejected.exists())
        no_labels=self.dir/'not-opted-in.html'
        self.invoke('coverwhy_team_dashboard',*args,*overlay,'--output',no_labels,expected=2)
        self.assertFalse(no_labels.exists())
        print(json.dumps({'source_lines':len(rows),'native_status_counts':observed}),flush=True)
        executable=os.environ.get('COVERWHY_SOURCE_OVERLAY_BROWSER')
        if not executable:return
        from playwright.sync_api import sync_playwright
        with sync_playwright() as pw:
            browser=pw.chromium.launch(executable_path=executable,args=['--no-sandbox'])
            try:
                for width in (320,1100):
                    view=browser.new_page(viewport={'width':width,'height':720});requests=[];errors=[]
                    view.on('request',lambda req:requests.append(req.url));view.on('pageerror',lambda e:errors.append(str(e)))
                    view.route('http://**',lambda route:route.abort());view.route('https://**',lambda route:route.abort())
                    view.goto(output.as_uri())
                    for cls in ('drill-repo','drill-branch','drill-scope','drill-run'):
                        summary=view.locator(f'details.{cls} > summary').first
                        summary.focus();self.assertTrue(summary.evaluate('e=>e===document.activeElement'));view.keyboard.press('Enter')
                    file=view.locator('details.drill-file').filter(has_text=FILE).first.locator(':scope > summary')
                    file.focus();view.keyboard.press('Enter')
                    source_summary=view.locator('details.drill-source > summary').first
                    source_summary.focus();view.keyboard.press('Enter')
                    region=view.locator('.source-overlay-region');region.focus()
                    self.assertTrue(region.evaluate('e=>e===document.activeElement'))
                    self.assertEqual(region.get_by_role('row').count(),len(rows)+1)
                    self.assertTrue(region.get_by_role('columnheader',name='Saved report status').is_visible())
                    self.assertGreater(region.get_by_text('Not in measured report (unknown)',exact=True).count(),0)
                    self.assertLessEqual(view.evaluate('document.documentElement.scrollWidth'),width)
                    if width==320:self.assertTrue(region.evaluate('e=>{if(e.scrollWidth<=e.clientWidth)return true;e.scrollLeft=80;return e.scrollLeft>0}'))
                    self.assertEqual(requests,[output.as_uri()]);self.assertFalse(errors)
                    print(json.dumps({'source_overlay_viewport':width,'requests':len(requests),'errors':len(errors)}),flush=True)
                    view.close()
            finally:browser.close()


if __name__=='__main__':unittest.main()
