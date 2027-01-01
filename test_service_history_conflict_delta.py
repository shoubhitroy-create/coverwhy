"""A rejected contradictory run must not be a compared service-history edge."""
import hashlib
import http.client
import json
import secrets
import threading
from urllib.parse import urlencode

import coverwhy_service_contract as contract
import coverwhy_service_scoped_http as capability
import test_service_native_fixtures as native
from test_service_dashboard import run_dashboard
from test_service_scoped_http import config, row
from test_service_store import StoreCase, evidence, scope, B, when


class ConflictEdgeControls(StoreCase):
    def test_both_incident_edges_withheld_raw_counts_and_unrelated_repo_unchanged(self):
        self.put(evidence('r1', 1, [scope(1, 3)]), evidence('r2', 2, [scope(2, 3)]),
                 evidence('r3', 3, [scope(3, 3)]), evidence('r4', 4, [scope(4, 5)]))
        self.put(evidence('r2', 5, [scope(0, 3)], commit=B), result='conflict')
        self.put(evidence('r3', 3, repository='org/other'))
        self.put(evidence('r3', 6, repository='org/other', native='failed'), result='conflict')
        self.assertEqual(self.deltas(), {'r4':'compared','r3':'previous_has_conflicts',
                                         'r2':'current_has_conflicts','r1':'no_previous_run_in_window'})
        items = self.history()['items']
        self.assertEqual([(r['run_id'], r['covered'], r['measured'], r['conflicts'], r['gate']) for r in items],
                         [('r4',4,5,0,'passed'),('r3',3,3,0,'passed'),('r2',2,3,1,'passed'),('r1',1,3,0,'passed')])
        for limit in (1, 2, 3, 4):
            self.assertEqual(self.pages('history','demo','org/app','main','total',limit=limit), items)
        self.assertEqual(self.deltas(since=when(3)), {'r4':'compared','r3':'no_previous_run_in_window'})
        self.assertEqual(self.deltas(until=when(3)), {'r2':'current_has_conflicts','r1':'no_previous_run_in_window'})

    def test_existing_gap_and_timestamp_reasons_keep_precedence(self):
        self.put(evidence('r1', 1, [scope(1, 2)]), evidence('r2', 2, [scope(state='missing',unit=None)]),
                 evidence('r3', 3, [scope(2, 2)]), evidence('r4', 3, [scope(1, 2)]))
        self.put(evidence('r2', 5, [scope(0, 2)], commit=B), result='conflict')
        self.put(evidence('r3', 6, [scope(0, 2)], commit=B), result='conflict')
        actual = self.deltas()
        self.assertEqual(actual['r2'], 'current_not_observed')
        self.assertEqual(actual['r3'], 'timestamp_not_unique')
        self.assertEqual(actual['r4'], 'timestamp_not_unique')


class NativeConflictHistory(native.Case):
    def inputs(self):
        fmt = 'coverage-py'
        name = native.POLICY_REPORTS['python', fmt]
        qa,qb = native.SERVICE_JUNIT['python']
        paths, pins, expected = {}, {}, {}
        for day, revision in enumerate(('base','head','renamed','inflated'), 1):
            policy = self.check(revision, {'python': (fmt, [revision+'/'+name])},
                                components={'python': {'paths':['py/**'], 'project':{'min':'1'}}},
                                project={'min':'1'})
            self.assertEqual(policy[0],0)
            path, built = self.build(revision, native.COMMITS[revision], policy=policy,
                                     junit=[revision+'/'+qa,revision+'/'+qb], shards=(2,2), day=day)
            self.assertEqual(built['gate'],'passed')
            self.store(path)
            paths[revision], pins[revision] = path, built['digest']
            files, units = native.oracle.read_report(native.FIXTURES/'out'/revision/name,fmt)
            expected[revision] = native.oracle.totals(files, units)['lines']
        return paths,pins,expected

    def query_history(self, scope_name='total', extra=(), scoped=False):
        if scoped:
            args = ['-m','coverwhy_service_scoped','--db',self.dir/'evidence.db',
                    '--allow-project','native','--allow-repository','fixtures',
                    'history','--branch','main','--scope',scope_name,*extra]
        else:
            args = ['-m','coverwhy_service','query','history','--db',self.dir/'evidence.db',
                    '--project','native','--repository','fixtures','--branch','main','--scope',scope_name,*extra]
        result = native.python(*args,cwd=self.dir)
        self.assertEqual(result.returncode,0,result.stderr)
        return result.stdout.encode('ascii')

    def conflict(self,path):
        changed = json.loads(path.read_bytes())
        changed['observed_at']='2026-01-09T00:00:00Z'
        rejected=self.dir/'rejected.json'
        rejected.write_bytes(contract.canonical(changed))
        receipt=self.store(rejected,expect=3)
        self.assertEqual(receipt['counts']['conflict'],1)

    def test_actual_native_history_conflict_delta_and_cross_surface_pagination(self):
        paths,pins,expected=self.inputs()
        before=json.loads(self.query_history())['items']
        self.assertEqual([r['run_id'] for r in before],['inflated','renamed','head','base'])
        self.assertEqual([r['delta']['status'] for r in before],['compared','compared','compared','withheld'])
        self.conflict(paths['head'])
        expected_reason={'inflated':'compared','renamed':'previous_has_conflicts',
                         'head':'current_has_conflicts','base':'no_previous_run_in_window'}
        for name in ('total','flag:python','component:python'):
            raw=self.query_history(name)
            self.assertEqual(raw,self.query_history(name,scoped=True))
            items=json.loads(raw)['items']
            self.assertEqual([r['run_id'] for r in items],['inflated','renamed','head','base'])
            self.assertEqual({r['run_id']:r['delta'].get('reason','compared') for r in items},expected_reason)
            self.assertEqual([r['conflicts'] for r in items],[0,0,1,0])
            for r in items:
                self.assertEqual((r['covered'],r['measured']),expected[r['run_id']])
                self.assertEqual(r['gate'],'passed')
                self.assertEqual(r['digest'],pins[r['run_id']])
            # Raw retained coverage, identity and service gate did not change
            # when the conflicting later envelope was rejected.
            self.assertEqual([(r['covered'],r['measured'],r['digest'],r['gate']) for r in items],
                             [(r['covered'],r['measured'],r['digest'],r['gate']) for r in before])
            for limit in (1,2,4):
                collected=[]; cursor=None
                while True:
                    extra=['--limit',str(limit),*(['--cursor',cursor] if cursor else [])]
                    page=json.loads(self.query_history(name,extra,scoped=True))
                    collected+=page['items']; cursor=page['next_cursor']
                    if cursor is None: break
                self.assertEqual(collected,items)
        # Actual local scoped HTTP uses the same guarded reader response.
        token=secrets.token_urlsafe(32)
        server=capability.CapabilityServer(self.dir/'evidence.db',
                                            config([row(token,('native','fixtures'))]))
        self.assertEqual(server.server_address[0],'127.0.0.1')
        thread=threading.Thread(target=server.serve_forever,kwargs={'poll_interval':.05},daemon=True)
        thread.start()
        try:
            cursor=None; records=[]
            while True:
                params={'branch':'main','scope':'total','limit':'1',**({'cursor':cursor} if cursor else {})}
                extra=['--limit','1',*(['--cursor',cursor] if cursor else [])]
                connection=http.client.HTTPConnection('127.0.0.1',server.server_port,timeout=10)
                try:
                    connection.request('GET','/v1/history?'+urlencode(params),headers={'Authorization':'Bearer '+token})
                    answer=connection.getresponse(); body=answer.read()
                    self.assertEqual(answer.status,200)
                    self.assertFalse(token.encode('ascii') in body)
                    self.assertTrue(body==self.query_history('total',extra,scoped=True))
                finally:
                    connection.close()
                page=json.loads(body); records+=page['items']; cursor=page['next_cursor']
                if cursor is None: break
            self.assertEqual(records,json.loads(self.query_history())['items'])
        finally:
            server.shutdown(); server.drain(); server.server_close(); thread.join(5)
        # Existing saved-run dashboard already has the same conservative
        # conflict incident-edge rule. Verify actual separately pinned bodies.
        args=[]
        for revision in ('base','head','renamed','inflated'):
            raw=native.python('-m','coverwhy_service_scoped','--db',self.dir/'evidence.db',
                              '--allow-project','native','--allow-repository','fixtures',
                              'run','--run-id',revision,cwd=self.dir)
            self.assertEqual(raw.returncode,0,raw.stderr)
            path=self.dir/('query-'+revision+'.json'); data=raw.stdout.encode('ascii');path.write_bytes(data)
            args+=['--service-run','native','fixtures','main',native.COMMITS[revision],revision,'total',
                   pins[revision],hashlib.sha256(data).hexdigest(),path]
        out=self.dir/'history.html'
        done=run_dashboard(self.dir,*args,'--service-history','--output',out)
        self.assertEqual(done.returncode,0,done.stderr)
        html=out.read_text()
        self.assertEqual(html.count('Withheld:'),2)
        self.assertIn('rejected conflicts recorded',html)
        self.assertIn('+57 covered; +63 measured',html)
