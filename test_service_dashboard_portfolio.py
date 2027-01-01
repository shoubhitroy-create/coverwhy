"""Selected repository portfolio unit and real scoped-store controls."""
from __future__ import annotations

import copy
import hashlib
import json
import unittest

import coverwhy_service_dashboard as adapter
import coverwhy_service_contract as contract
import test_service_native_fixtures as native
from test_service_dashboard import run_dashboard
import test_service_dashboard_history as history_tests


class PortfolioTests(unittest.TestCase):
    def row(self, day=1, repo="org/private", covered=1, measured=3, unit="lines"):
        row = history_tests.ComparisonTests().row(day, covered, measured, unit)
        row["identity"]["repository"] = repo
        row["native"]["exit_code"] = 0
        row["tests"].update(records=1, skipped=0)
        row["shards"].update(expected=1, received=1)
        return row

    def summary(self, rows, labels=False):
        return adapter._portfolio(rows, labels).split('</table>', 1)[0]

    def test_group_interleaving_and_local_global_links(self):
        a, b, c, d = self.row(1), self.row(5, "org/neighbor"), self.row(2, covered=2), self.row(6, "org/neighbor", covered=2)
        page = adapter._portfolio([a,b,c,d], False)
        summary = page.split('</table>',1)[0]
        self.assertIn('Repository 1 / group 1', summary); self.assertIn('Repository 2 / group 2', summary)
        self.assertIn('href="#service-run-3"', summary); self.assertIn('href="#service-run-4"', summary)
        self.assertIn('href="#service-portfolio-history-1"', summary)
        self.assertEqual(page.count('+1 covered; +0 measured'),2)
        self.assertNotIn('org/private',page);self.assertNotIn('org/neighbor',page)
        self.assertIn('No cross-repository total',page)
        for n in range(1,5):self.assertIn(f'href="#service-run-{n}"',page)
        other_scope=copy.deepcopy(a);other_scope['scope']='flag:unit'
        self.assertIn('Repository 1 / group 3 (flag scope)',self.summary([a,b,other_scope]))

    def test_latest_tie_no_fallback_and_missing_conflict(self):
        a=self.row(1,covered=3);b=self.row(2,covered=2); c=self.row(1,'org/neighbor')
        latest=copy.deepcopy(b); latest['identity']['run_id']='tied';latest['scope_record']['covered']=1
        summary=self.summary([a,b,c,latest]);self.assertIn('Ambiguous: tied latest',summary)
        self.assertNotIn('2 / 3 lines',summary);self.assertNotIn('3 / 3 lines',summary)
        self.assertIn('href="#service-run-2"',summary);self.assertIn('href="#service-run-4"',summary)
        for mutate, expected in ((lambda r:r.update(scope_record=None),'Selected scope missing'),
                                 (lambda r:r['scope_record'].update(state='carried'),'carried; no current'),
                                 (lambda r:r.update(conflicts=1),'current verdict withheld'),
                                 (lambda r:r['scope_record'].update(state='incomplete'),'incomplete; no current')):
            with self.subTest(expected=expected):
                last=copy.deepcopy(b);mutate(last);summary=self.summary([a,c,last])
                self.assertIn(expected,summary);self.assertNotIn('3 / 3 lines',summary)

    def test_latest_native_failure_junit_and_unit_mismatch(self):
        a,b,c=self.row(1),self.row(2,unit='statements'),self.row(1,'org/neighbor')
        self.assertIn('Withheld: coverage unit changed',adapter._portfolio([a,c,b],False))
        b['native'].update(status='failed',exit_code=1);b['tests'].update(passed=0,failed=1);b['gate']='native_failed'
        summary=self.summary([a,c,b],True)
        self.assertIn('Caller-declared failed; exit 1',summary);self.assertIn('1 failed',summary);self.assertIn('native_failed',summary)
        self.assertIn('org/private',summary)

    def test_single_repo_or_reverse_rejected_and_flags_exclusive(self):
        a,b,c=self.row(1),self.row(2),self.row(1,'org/neighbor')
        for records in ([a,b],[b,c,a]):
            with self.assertRaises(adapter.ServiceDashboardError):adapter._portfolio(records,False)
        with self.assertRaises(adapter.ServiceDashboardError):adapter.render([a,c],False,True,True)


class PortfolioScopedNative(native.Case):
    def test_real_native_scoped_queries_and_foreign_refusal(self):
        # Real retained native Python report fixtures, two controlled repository identities.
        # Distinct actual independent projects are verified in the external native replay.
        specs=[('base','one',1),('head','two',1),('head','one',2),('failing','two',2)]
        args=[]
        for n,(rev,repo,day) in enumerate(specs,1):
            report=native.POLICY_REPORTS['python','coverage-py'];commit=native.COMMITS[rev]
            policy=self.check(rev,{'unit':('coverage-py',[rev+'/'+report])},project={'min':'1'})
            self.assertEqual(policy[0],0)
            raw=self.dir/f'evidence-{n}.json'
            native_args=['build','--project','portfolio','--repository',repo,'--branch','main','--commit',commit,
                         '--run-id',f'run-{n}','--observed-at',f'2026-01-{day:02}T00:00:00Z','--native-status',
                         'failed' if rev=='failing' else 'passed','--native-exit','1' if rev=='failing' else '0',
                         '--shards-expected','2','--shards-received','2','--policy-report',policy[3],
                         '--policy-exit',policy[0],'--policy-mode','strict','--out',raw]
            for junit in native.SERVICE_JUNIT['python']:native_args += ['--junit',native.FIXTURES/'out'/rev/junit]
            result=self.service(*native_args);self.store(raw)
            done=native.python('-m','coverwhy_service_scoped','--db',self.dir/'evidence.db','--allow-project','portfolio',
                               '--allow-repository',repo,'run','--run-id',f'run-{n}',cwd=self.dir)
            self.assertEqual(done.returncode,0,done.stderr)
            query=self.dir/f'q-{n}.json';query.write_bytes(done.stdout.encode('ascii'))
            row=json.loads(done.stdout)['items'][0];self.assertEqual(row['digest'],result['digest'])
            args.append(['--service-run','portfolio',repo,'main',commit,f'run-{n}','total',result['digest'],
                         hashlib.sha256(query.read_bytes()).hexdigest(),query])
        bad=native.python('-m','coverwhy_service_scoped','--db',self.dir/'evidence.db','--allow-project','portfolio',
                          '--allow-repository','one','runs','--repository','two',cwd=self.dir)
        self.assertEqual(bad.returncode,2);self.assertFalse(bad.stdout)
        out=self.dir/'portfolio.html';flat=[x for row in args for x in row]
        self.assertEqual(run_dashboard(self.dir,*flat,'--service-portfolio','--output',out).returncode,0)
        page=out.read_text();self.assertIn('+8 covered; +8 measured',page)
        self.assertIn('native_failed',page);self.assertEqual(page.count('Withheld:'),1)
        self.assertIn('href="#service-run-3"',page);self.assertIn('href="#service-run-4"',page)
        refused=self.dir/'refused.html'
        for attempt in ([*flat,'--service-history','--service-portfolio'],[*args[0],*args[2],'--service-portfolio'],
                        [*args[2],*args[1],*args[0],'--service-portfolio']):
            self.assertEqual(run_dashboard(self.dir,*attempt,'--output',refused).returncode,2);self.assertFalse(refused.exists())
