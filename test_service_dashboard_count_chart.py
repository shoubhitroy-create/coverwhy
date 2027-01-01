"""Ordinary saved selected coverage-count chart; no new comparison semantics."""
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

import coverwhy_service_contract as contract
import coverwhy_service_dashboard as adapter
import test_service_native_fixtures as native
import test_service_dashboard_history as history_test
import test_service_dashboard_portfolio as portfolio_test

ROOT = Path(__file__).resolve().parent
NS = '{http://www.w3.org/2000/svg}'


def charts(html):
    return [ET.fromstring(text) for text in re.findall(r'<svg\b[^>]*class="service-count-chart"[^>]*>.*?</svg>', html, re.S)]


def edges(chart, series):
    return [(int(line.attrib['data-from']), int(line.attrib['data-to']))
            for line in chart.findall(NS + 'line') if line.get('class') == series + '-edge']


class ChartSemantics(unittest.TestCase):
    def row(self, day, c=1, m=3, unit='lines'):
        return history_test.ComparisonTests().row(day, c, m, unit)

    def test_chart_gaps_do_not_bridge_and_raw_units_are_not_mixed(self):
        a, b, c, d, e = [self.row(i, i, i + 2) for i in range(1, 6)]
        c['scope_record'].update(covered=0, measured=0)
        html = adapter._history([a,b,c,d,e],False)
        chart, = charts(html)
        self.assertEqual(edges(chart,'covered'),[(1,2),(4,5)])
        self.assertEqual(edges(chart,'measured'),[(1,2),(4,5)])
        self.assertEqual([int(node.get('data-position')) for node in chart.findall(NS+'text')
                          if node.get('class')=='count-gap'],[3])
        self.assertIn('Withheld:',html)
        mixed = adapter._history([a,self.row(2,1,4,'statements')],False)
        self.assertFalse(charts(mixed))
        self.assertIn('differing coverage units',mixed)
        b['native']['status']='failed'
        none = adapter._history([a,b],False)
        self.assertFalse(charts(none))
        self.assertIn('No comparable adjacent selected counts to plot',none)

    def test_portfolio_group_charts_have_local_order_and_unique_labels(self):
        a,b,c,d = (portfolio_test.PortfolioTests().row(1,'one'),portfolio_test.PortfolioTests().row(1,'two'),
                   portfolio_test.PortfolioTests().row(2,'one'),portfolio_test.PortfolioTests().row(2,'two'))
        html=adapter._portfolio([a,b,c,d],False)
        first,second=charts(html)
        for chart in (first,second):
            self.assertEqual(edges(chart,'covered'),[(1,2)])
            self.assertEqual(edges(chart,'measured'),[(1,2)])
        self.assertNotEqual(first.get('aria-labelledby'),second.get('aria-labelledby'))
        self.assertIn('href="#service-run-3"',html)
        self.assertIn('href="#service-run-4"',html)


class ActualNativeCountChart(native.Case):
    def dashboard(self, args, name, labels=False):
        target=self.dir/name
        result=subprocess.run([sys.executable,'-m','coverwhy_team_dashboard',*map(str,args),
                               '--service-history', *(( '--show-labels',) if labels else ()), '--output',str(target)],
                              cwd=self.dir, env={**os.environ,'PYTHONPATH':str(ROOT),'PYTHONDONTWRITEBYTECODE':'1'},
                              capture_output=True,timeout=60)
        self.assertEqual(result.returncode,0,result.stderr.decode())
        return target,target.read_text()

    def test_native_chart_preserves_counts_and_explicit_gaps(self):
        self.assertFalse(native.oracle.checksum_problems(native.FIXTURES))
        args, counts=[],[]
        with mock.patch.object(native,'ROOT',ROOT):
            for n,(rev,state,shards) in enumerate((('base','passed',(2,2)),('head','passed',(2,2)),
                    ('failing','failed',(2,2)),('renamed','passed',(2,2)),('inflated','passed',(2,1))),1):
                run=f'own-run-{n}';commit=native.COMMITS[rev];fmt='coverage-py';report=native.POLICY_REPORTS['python',fmt]
                files,units=native.oracle.read_report(native.FIXTURES/'out'/rev/report,fmt)
                counts.append(tuple(native.oracle.totals(files,units)['lines']))
                policy=self.check(rev,{'unit':(fmt,[rev+'/'+report])},project={'min':'1'})
                self.assertEqual(policy[0],0)
                path,built=self.build(run,commit,policy=policy,junit=[rev+'/'+x for x in native.SERVICE_JUNIT['python']],
                                      native=(state,int(state=='failed')),shards=shards,day=n,project='own-chart')
                self.store(path)
                if n==4:
                    # Ordinary conflicting submission: same run ID and different observed time.
                    other=json.loads(path.read_bytes());other['observed_at']='2026-01-10T00:00:00Z'
                    conflict=self.dir/'rejected.json';conflict.write_bytes(contract.canonical(other));self.store(conflict,expect=3)
                result=native.python('-m','coverwhy_service','query','run','--db',self.dir/'evidence.db',
                                     '--project','own-chart','--repository','fixtures','--run-id',run,cwd=self.dir)
                self.assertEqual(result.returncode,0,result.stderr)
                raw=result.stdout.encode('ascii');query=self.dir/f'q-{n}.json';query.write_bytes(raw)
                item=json.loads(raw)['items'][0];self.assertEqual(item['digest'],built['digest'])
                total,=[r for r in item['scopes'] if r['name']=='total']
                if n!=5:self.assertEqual((total['covered'],total['measured']),counts[-1])
                args += ['--service-run','own-chart','fixtures','main',commit,run,'total',built['digest'],
                         hashlib.sha256(raw).hexdigest(),query]
        paths=[]
        for labels in (False,True):
            target,html=self.dashboard(args,f'chart-{labels}.html',labels)
            paths.append((target,labels))
            chart,=charts(html)
            self.assertEqual(chart.get('role'),'img')
            self.assertEqual(edges(chart,'covered'),[(1,2)])
            self.assertEqual(edges(chart,'measured'),[(1,2)])
            self.assertEqual([int(node.get('data-position')) for node in chart.findall(NS+'text')
                              if node.get('class')=='count-gap'],[3,4,5])
            markers=[node for node in chart.findall(NS+'circle') if node.get('class')=='covered-point']
            self.assertEqual([int(node.get('data-count')) for node in markers],[counts[0][0],counts[1][0]])
            measured=[node for node in chart.findall(NS+'rect') if node.get('class')=='measured-point']
            self.assertEqual([int(node.get('data-count')) for node in measured],[counts[0][1],counts[1][1]])
            self.assertIn(f'{counts[0][0]:,} / {counts[0][1]:,} lines',html)
            self.assertIn(f'{counts[1][0]:,} / {counts[1][1]:,} lines',html)
            self.assertEqual(html.count('Withheld:'),3)
            self.assertIn('not elapsed time',html)
            self.assertIn('Exact values',html)
            self.assertEqual('own-chart' in html,labels)
        print(json.dumps({'native_raw_counts':counts,'comparison_edges':[(1,2)],'gaps':[3,4,5]}),flush=True)
        executable=os.environ.get('COVERWHY_COUNT_CHART_BROWSER')
        if not executable:return
        from playwright.sync_api import sync_playwright
        with sync_playwright() as pw:
            browser=pw.chromium.launch(executable_path=executable,args=['--no-sandbox'])
            try:
                for width in (320,1100):
                    for target,labels in paths:
                        page=browser.new_page(viewport={'width':width,'height':720});requests=[];errors=[]
                        page.on('request',lambda req:requests.append(req.url));page.on('pageerror',lambda e:errors.append(str(e)))
                        page.route('http://**',lambda route:route.abort());page.route('https://**',lambda route:route.abort())
                        page.goto(target.as_uri())
                        region=page.get_by_role('region',name='Selected service raw count chart')
                        region.focus();self.assertTrue(region.evaluate('e=>e===document.activeElement'))
                        self.assertTrue(region.get_by_role('img',name='Selected covered and measured counts').is_visible())
                        self.assertLessEqual(page.evaluate('document.documentElement.scrollWidth'),width)
                        if width==320:self.assertTrue(region.evaluate('e=>{e.scrollLeft=80;return e.scrollLeft>0}'))
                        self.assertTrue(page.get_by_role('table',name='Selected saved service observations — count movement only').is_visible())
                        self.assertEqual(requests,[target.as_uri()]);self.assertFalse(errors)
                        self.assertEqual('own-chart' in page.locator('body').inner_text(),labels)
                        print(json.dumps({'chart_browser':width,'labels':labels,'requests':len(requests),'errors':len(errors)}),flush=True)
                        page.close()
            finally:browser.close()


if __name__ == '__main__':
    unittest.main()
