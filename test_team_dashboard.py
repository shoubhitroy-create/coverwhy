"""Controlled history producer and static dashboard checks; no hosted service."""
import contextlib
import io
import json
import os
from pathlib import Path
import shutil
import tempfile
import unittest

import coverwhy_history as history
import coverwhy_team_dashboard as dashboard


class TeamDashboardTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.directory = Path(self.tmp.name)
        self.db = self.directory / 'history.sqlite'
        self.context = ['project', 'main', 'unit', '-']
        self.commit = '1' * 40
        self.cmd('init', '--flags')
        self.report = self.directory / 'private-input.out'
        self.report.write_text('mode: set\nprivate/source.go:1.1,2.1 1 1\nprivate/source.go:3.1,4.1 1 0\n')
        self.record('first', '2026-01-01T00:00:00Z')
        self.report.write_text('mode: set\nprivate/source.go:1.1,2.1 1 1\n')
        self.record('second', '2026-01-02T00:00:00Z')

    def cmd(self, command, *args, ctx=None):
        prefix = [command, '--db', str(self.db)]
        if command != 'init':
            p,b,s,f = ctx or self.context
            prefix += ['--project',p,'--branch',b,'--scope',s]
            if f != '-': prefix += ['--flag', f]
        stdout = io.StringIO()
        with contextlib.redirect_stdout(stdout):
            code = history.main(prefix + list(args))
        self.assertEqual(code, 0)
        return json.loads(stdout.getvalue())

    def record(self, run, when, ctx=None, gap=False, omitted=False):
        options = ['--run-id',run,'--commit',self.commit,'--observed-at',when]
        if gap:
            options += ['--no-reports']
            if omitted: options += ['--omitted']
        else:
            options += ['--coverage',str(self.report),'--complete','--ci-state','passed']
        return self.cmd('record', *options, ctx=ctx)

    def write(self, doc, name='history.json'):
        path = self.directory / name
        path.write_text(json.dumps(doc), encoding='utf-8')
        return str(path)

    def invoke(self, doc, ctx=None, title=None, labels=False, output='out.html'):
        target = self.directory / output
        args = ['--series', *(ctx or self.context), self.write(doc), '--output', str(target)]
        if title is not None: args += ['--title',title]
        if labels: args += ['--show-labels']
        with contextlib.redirect_stderr(io.StringIO()):
            code = dashboard.main(args)
        return code, target

    def test_native_trend_and_private_defaults(self):
        code, target = self.invoke(self.cmd('trend'))
        self.assertEqual(code,0)
        page = target.read_text()
        self.assertIn('denominator shrank',page)
        self.assertIn('1 / 2 statements',page)
        self.assertIn('1 / 1 statements',page)
        self.assertNotIn('private/source.go',page)
        self.assertNotIn(self.commit,page)
        self.assertNotIn('>first<',page)

    def test_saved_failed_junit_visible_beside_declared_pass(self):
        ctx=['project','main','test-only','-']
        report=self.directory/'test-results.xml'
        report.write_text('<testsuite name="suite" tests="1" failures="1" errors="0" skipped="0"><testcase name="test"><failure/></testcase></testsuite>')
        self.cmd('record','--run-id','failed','--commit',self.commit,'--observed-at','2026-01-01T00:00:00Z',
                 '--tests',str(report),'--complete','--ci-state','passed',ctx=ctx)
        code,target=self.invoke(self.cmd('trend',ctx=ctx),ctx)
        self.assertEqual(code,0)
        page=target.read_text()
        self.assertIn('0 observed; 1 not collected; 0 incomplete or unavailable', page)
        self.assertIn('Series 1 (unflagged) coverage history table', page)
        self.assertIn('1 recorded testcases',page)
        self.assertIn('1 failure',page)
        self.assertIn('declared CI passed, but a saved failure/error is recorded',page)
        report.write_text('<testsuite name="suite" tests="2" failures="0" errors="0" skipped="0"><testcase name="test"/></testsuite>')
        self.cmd('record','--run-id','incomplete','--commit',self.commit,'--observed-at','2026-01-02T00:00:00Z',
                 '--tests',str(report),'--ci-state','unknown',ctx=ctx)
        self.record('gap','2026-01-03T00:00:00Z',ctx,gap=True)
        code,target=self.invoke(self.cmd('trend',ctx=ctx),ctx,output='test-evidence.html')
        self.assertEqual(code,0)
        page=target.read_text()
        self.assertIn('incomplete; 1 recorded testcases',page)
        self.assertIn('not collected',page)

    def test_unicode_and_html_escape(self):
        title = 'Δ Ω <script>alert(1)</script>'
        code,target = self.invoke(self.cmd('trend'), title=title)
        self.assertEqual(code,0)
        self.assertIn('Δ Ω &lt;script&gt;alert(1)&lt;/script&gt;',target.read_text())
        self.assertNotIn('<script>',target.read_text())

    def test_missing_expected_and_unlisted(self):
        doc = self.cmd('audit-trend','--expect','first',self.commit,'2026-01-01T00:00:00Z',
                       '--expect','absent',self.commit,'2026-01-03T00:00:00Z')
        code,target = self.invoke(doc, labels=True)
        self.assertEqual(code,0)
        page=target.read_text()
        self.assertIn('missing expected run',page)
        self.assertIn('Unmatched records',page)
        self.assertIn('second',page)
        self.assertIn(self.commit,page)

    def test_mismatched_expected_run(self):
        doc=self.cmd('audit-trend','--expect','first','2'*40,'2026-01-01T00:00:00Z',
                     '--expect','second',self.commit,'2026-01-02T00:00:00Z')
        code,target=self.invoke(doc)
        self.assertEqual(code,0)
        self.assertIn('run identity mismatch',target.read_text())

    def test_invalid_counts_and_forged_delta(self):
        doc=self.cmd('trend'); doc['rows'][0]['coverage']['covered']=99
        code,target=self.invoke(doc); self.assertEqual(code,2); self.assertFalse(target.exists())
        doc=self.cmd('trend'); doc['rows'][1]['deltas']['coverage']['covered']=99
        code,target=self.invoke(doc); self.assertEqual(code,2); self.assertFalse(target.exists())

    def test_duplicate_run_is_not_two_executions(self):
        doc=self.cmd('trend'); doc['rows'].append(doc['rows'][-1])
        code,target=self.invoke(doc); self.assertEqual(code,2); self.assertFalse(target.exists())

    def test_branch_scope_and_flag_mismatch(self):
        for ctx in (['project','other','unit','-'],['project','main','integration','-'],['project','main','unit','suite']):
            code,target=self.invoke(self.cmd('trend'),ctx)
            self.assertEqual(code,2); self.assertFalse(target.exists())

    def test_flag_omission_and_isolated_navigation(self):
        ctx=['project','main','unit','suite']
        self.record('first','2026-01-01T00:00:00Z',ctx, gap=True,omitted=True)
        flagged=self.write(self.cmd('trend',ctx=ctx),'flag.json')
        base=self.write(self.cmd('trend'),'base.json'); target=self.directory/'nav.html'
        code=dashboard.main(['--series',*self.context,base,'--series',*ctx,flagged,'--output',str(target)])
        self.assertEqual(code,0)
        page=target.read_text(); self.assertIn('intentional flag omission',page)
        self.assertIn('href="#series-2"',page); self.assertIn('Series 2 (named flag)',page)
        with contextlib.redirect_stderr(io.StringIO()):
            self.assertEqual(dashboard.main(['--series',*self.context,base,'--series',*self.context,base,
                                            '--output',str(self.directory/'duplicate.html')]),2)

    def test_truncated_and_tied_timestamp(self):
        self.record('tie','2026-01-01T00:00:00Z')
        code,target=self.invoke(self.cmd('trend','--limit','2'))
        self.assertEqual(code,0)
        text=target.read_text(); self.assertIn('Truncated trend',text); self.assertIn('ambiguous time',text)

    def test_empty_and_no_overwrite(self):
        ctx=['project','main','other','-']; doc=self.cmd('trend',ctx=ctx)
        code,target=self.invoke(doc,ctx); self.assertEqual(code,0)
        self.assertIn('0 selected records',target.read_text())
        before=target.read_bytes(); self.assertEqual(self.invoke(doc,ctx)[0],2)
        self.assertEqual(target.read_bytes(),before)

    def exchange_doc(self, *docs, ctx=None):
        try:
            import coverwhy_history_exchange as exchange
        except ImportError:
            self.skipTest('explicit source-only exchange preview not installed')
        series=ctx or self.context
        return exchange.merge_exports([json.dumps(d).encode() for d in docs],
                                      project=series[0],branch=series[1],scope=series[2],
                                      flag=None if series[3]=='-' else series[3])

    def exchange_invoke(self, doc, ctx=None, output='exchange.html', labels=False):
        target=self.directory/output
        args=['--exchange',*(ctx or self.context),self.write(doc,'exchange.json'),'--output',str(target)]
        if labels: args+=['--show-labels']
        with contextlib.redirect_stderr(io.StringIO()): code=dashboard.main(args)
        return code,target

    def test_exchange_clean_duplicate_and_privacy(self):
        trend=self.cmd('trend'); doc=self.exchange_doc(trend,trend)
        self.assertEqual(doc['distinct_exports'],1)
        code,target=self.exchange_invoke(doc); self.assertEqual(code,0)
        text=target.read_text(); self.assertIn('1 distinct normalized export(s), not distinct contributors',text)
        self.assertIn('denominator shrank',text); self.assertNotIn(self.commit,text)
        self.assertNotIn(doc['runs'][0]['evidence_sha256'],text)
        code,target=self.exchange_invoke(doc,output='labels.html',labels=True)
        self.assertEqual(code,0); self.assertIn(self.commit,target.read_text())

    def test_exchange_conflicting_aggregate_is_withheld(self):
        original=self.cmd('trend'); conflict=self.cmd('trend')
        conflict['rows'][1]['coverage']['covered']=0
        conflict['rows'][1]['coverage']['percentage_display']='0.000000'
        doc=self.exchange_doc(original,conflict)
        code,target=self.exchange_invoke(doc); self.assertEqual(code,0)
        text=target.read_text(); self.assertIn('conflicting aggregate observations',text)
        self.assertNotIn('0 / 1 statements',text); self.assertNotIn('1 / 1 statements',text)
        self.assertIn('missing or inconclusive run',text)

    def test_exchange_conflicting_time_uncertain_order(self):
        original=self.cmd('trend'); conflict=self.cmd('trend')
        conflict['rows'][1]['observed_at']='2026-01-03T00:00:00Z'
        doc=self.exchange_doc(original,conflict)
        code,target=self.exchange_invoke(doc); self.assertEqual(code,0)
        text=target.read_text(); self.assertIn('conflicting run identity',text)
        self.assertIn('uncertain; earliest asserted 2026-01-02T00:00:00Z',text)
        self.assertIn('conflicting run order',text)

    def test_exchange_explicit_gap_never_bridges(self):
        audit=self.cmd('audit-trend','--expect','first',self.commit,'2026-01-01T00:00:00Z',
                       '--expect','gap',self.commit,'2026-01-01T12:00:00Z',
                       '--expect','second',self.commit,'2026-01-02T00:00:00Z')
        doc=self.exchange_doc(audit)
        code,target=self.exchange_invoke(doc); self.assertEqual(code,0)
        text=target.read_text(); self.assertIn('expected run not recorded',text)
        self.assertEqual(text.count('missing or inconclusive run'),2)
        self.assertNotIn('denominator shrank',text)
        self.assertIn('Inventory limited or inconclusive',text)

    def test_exchange_reconciled_gap_remains_a_saved_claim(self):
        audit=self.cmd('audit-trend','--expect','first',self.commit,'2026-01-01T00:00:00Z',
                       '--expect','later',self.commit,'2026-01-03T00:00:00Z')
        self.record('later','2026-01-03T00:00:00Z')
        doc=self.exchange_doc(audit,self.cmd('trend'))
        code,target=self.exchange_invoke(doc); self.assertEqual(code,0)
        self.assertIn('observed export reconciles gap',target.read_text())
        self.assertIn('not distinct contributors or CI runs',target.read_text())

    def test_exchange_forged_selected_digest_rejected(self):
        doc=self.exchange_doc(self.cmd('trend'))
        doc['runs'][0]['evidence_sha256']='0'*64
        code,target=self.exchange_invoke(doc); self.assertEqual(code,2); self.assertFalse(target.exists())

    def test_exchange_forged_status_and_delta_rejected(self):
        for key,value in [('state','missing'),('reason','invented'),('deltas',{'coverage':{'status':'observed_delta'},'tests':{'status':'no_prior_in_timeline'}})]:
            doc=self.exchange_doc(self.cmd('trend')); doc['runs'][1][key]=value
            code,target=self.exchange_invoke(doc); self.assertEqual(code,2); self.assertFalse(target.exists())

    def test_exchange_context_modes_and_bounds(self):
        doc=self.exchange_doc(self.cmd('trend'))
        for ctx in (['project','other','unit','-'],['project','main','other','-'],['project','main','unit','suite']):
            code,target=self.exchange_invoke(doc,ctx); self.assertEqual(code,2); self.assertFalse(target.exists())
        self.assertEqual(self.invoke(doc)[0],2)
        self.assertEqual(self.exchange_invoke(self.cmd('trend'))[0],2)
        for key,value in [('schema','coverwhy-history-exchange-v2'),('distinct_exports',17),('limited_exports',2)]:
            tampered=self.exchange_doc(self.cmd('trend')); tampered[key]=value
            self.assertEqual(self.exchange_invoke(tampered)[0],2)
        doc['runs'][0]['claims'][0]['export_count']=2
        self.assertEqual(self.exchange_invoke(doc)[0],2)

    def test_exchange_keeps_partial_and_recorded_no_reports(self):
        ctx=['project','main','unit','suite']
        self.record('gap','2026-01-01T00:00:00Z',ctx,gap=True,omitted=True)
        self.cmd('record','--run-id','partial','--commit',self.commit,'--observed-at','2026-01-02T00:00:00Z',
                 '--coverage',str(self.report),'--ci-state','unknown',ctx=ctx)
        doc=self.exchange_doc(self.cmd('trend',ctx=ctx),ctx=ctx)
        code,target=self.exchange_invoke(doc,ctx=ctx); self.assertEqual(code,0)
        text=target.read_text(); self.assertIn('recorded no reports',text)
        self.assertIn('intentional flag omission',text)
        self.assertIn('incomplete or unattested observation',text)
        self.assertIn('saved observations only, not comparable',text)
        self.assertNotIn('denominator shrank',text)

    def test_exchange_multi_context_static_local_browser(self):
        ctx=['project','main','unit','suite']
        self.record('first','2026-01-01T00:00:00Z',ctx)
        doc=self.exchange_doc(self.cmd('trend',ctx=ctx),ctx=ctx)
        exchange_path=self.write(doc,'suite-exchange.json'); trend_path=self.write(self.cmd('trend'),'trend.json')
        target=self.directory/'mixed.html'
        args=['--series',*self.context,trend_path,'--exchange',*ctx,exchange_path,'--output',str(target)]
        self.assertEqual(dashboard.main(args),0)
        self.assertIn('href="#series-2"',target.read_text())
        dup=self.write(self.exchange_doc(self.cmd('trend')),'duplicate-exchange.json')
        with contextlib.redirect_stderr(io.StringIO()):
            self.assertEqual(dashboard.main(['--series',*self.context,trend_path,'--exchange',*self.context,dup,
                                            '--output',str(self.directory/'duplicate.html')]),2)
        if not os.environ.get('COVERWHY_TEAM_BROWSER'):
            self.skipTest('browser opt-in; CLI checks already succeeded')
        from playwright.sync_api import sync_playwright
        executable=shutil.which(os.environ['COVERWHY_TEAM_BROWSER']); self.assertTrue(executable)
        with sync_playwright() as pw:
            browser=pw.chromium.launch(executable_path=executable,headless=True,args=['--no-sandbox'])
            try:
                page=browser.new_page(viewport={'width':320,'height':700})
                requests=[];page.on('request',lambda request:requests.append(request.url))
                page.goto(target.as_uri())
                self.assertEqual(page.get_by_role('table').count(),2)
                self.assertEqual(page.get_by_role('navigation',name='Series').get_by_role('link').count(),2)
                page.keyboard.press('Tab');page.keyboard.press('Tab');page.keyboard.press('Enter')
                self.assertTrue(page.url.endswith('#series-2'))
                self.assertTrue(all(url.startswith('file:') for url in requests),requests)
                self.assertEqual(page.locator('script').count(),0)
            finally: browser.close()

    @unittest.skipUnless(os.environ.get('COVERWHY_TEAM_BROWSER'), 'explicit lightweight local browser opt-in')
    def test_local_accessible_browser_no_network(self):
        from playwright.sync_api import sync_playwright
        executable = shutil.which(os.environ['COVERWHY_TEAM_BROWSER'])
        self.assertTrue(executable)
        code,target=self.invoke(self.cmd('trend')); self.assertEqual(code,0)
        with sync_playwright() as pw:
            browser=pw.chromium.launch(executable_path=executable,headless=True,args=['--no-sandbox'])
            try:
                page=browser.new_page(viewport={'width':390,'height':700})
                requests=[]; page.on('request', lambda request: requests.append(request.url))
                page.goto(target.as_uri())
                self.assertEqual(page.get_by_role('heading',level=1).inner_text(),'Team coverage observations')
                self.assertEqual(page.get_by_role('navigation',name='Series').count(),1)
                self.assertEqual(page.get_by_role('table').count(),1)
                self.assertEqual(page.get_by_role('columnheader').count(),8)
                self.assertEqual(page.get_by_role('rowheader').count(),2)
                self.assertTrue(page.get_by_role('region',name='Coverage history table').evaluate('el => el.scrollWidth > el.clientWidth'))
                self.assertTrue(all(url.startswith('file:') for url in requests), requests)
                self.assertEqual(page.locator('script').count(),0)
            finally: browser.close()


if __name__ == '__main__':
    unittest.main()
