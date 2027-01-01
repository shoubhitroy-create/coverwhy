"""Real retained native SQLite queries expose partial source-commitment reuse."""
import hashlib
import json
import unittest

import coverwhy_service_dashboard as dashboard
import test_service_native_fixtures as native
from test_service_dashboard import run_dashboard
import test_service_dashboard_history as history_tests


class SourceOverlapTests(unittest.TestCase):
    def test_partial_overlap_blocks_incident_edges_and_preserves_failure_reason(self):
        a, b, c, d = [history_tests.ComparisonTests().row(day) for day in range(1, 5)]
        a['source_commitments'] = (('policy-report', 'p1', 80), ('junit-report', 'j1', 11))
        b['source_commitments'] = (('policy-report', 'p1', 80), ('junit-report', 'j2', 12))
        c['source_commitments'] = (('policy-report', 'p3', 88), ('junit-report', 'j3', 13))
        d['source_commitments'] = (('policy-report', 'p4', 99), ('junit-report', 'j3', 13))
        page = dashboard._history([a, b, c, d], False)
        self.assertEqual(page.count('Withheld:'), 3)
        self.assertIn('overlapping selected policy-report commitment', page)
        self.assertIn('overlapping selected JUnit-report commitment', page)
        self.assertNotIn('percentage points', page)
        b['native']['status'] = 'failed'
        page = dashboard._history([a, b, c, d], False)
        self.assertIn('current: native job failed', page)

    def test_digest_identity_does_not_depend_on_asserted_byte_count(self):
        a, b = [history_tests.ComparisonTests().row(day) for day in (1, 2)]
        a['source_commitments'] = (('policy-report', 'same', 10),)
        b['source_commitments'] = (('policy-report', 'same', 11),)
        page = dashboard._history([a, b], False)
        self.assertIn('Withheld:', page)
        self.assertIn('overlapping selected policy-report commitment', page)
        self.assertIn('Identical saved report bytes may recur in independent executions', page)
        self.assertIn('1 / 3 lines', page)
        self.assertNotIn('percentage points', page)


class NativePartialSourceReuse(native.Case):
    def inputs(self):
        report = native.POLICY_REPORTS['python', 'coverage-py']
        base = self.check('base', {'python': ('coverage-py', ['base/' + report])}, project={'min': '1'})
        head = self.check('head', {'python': ('coverage-py', ['head/' + report])}, project={'min': '1'})
        for policy in (base, head):
            self.assertEqual(policy[0], 0)
        qa, qb = native.SERVICE_JUNIT['python']
        # Two independent-looking saved aggregates deliberately reuse one
        # original coverage report or one set of JUnit reports. The third
        # group is a control with genuine distinct saved report files.
        cases = (
            ('coverage-reuse', 'first', 'head', head, ['head/' + qa], 1),
            ('coverage-reuse', 'second', 'head', head, ['head/' + qb], 2),
            ('junit-reuse', 'first', 'base', base, ['base/' + qa, 'base/' + qb], 1),
            ('junit-reuse', 'second', 'head', head, ['base/' + qa, 'base/' + qb], 2),
            ('independent-control', 'first', 'base', base, ['base/' + qa, 'base/' + qb], 1),
            ('independent-control', 'second', 'head', head, ['head/' + qa, 'head/' + qb], 2),
        )
        args, items, pins = [], [], {}
        for project, run_id, revision, policy, junit, day in cases:
            target, built = self.build(run_id, native.COMMITS[revision], policy=policy, junit=junit,
                                       shards=(len(junit), len(junit)), day=day, project=project)
            self.assertEqual(built['gate'], 'passed')
            pins[project, run_id] = built['digest']
            self.store(target)
        for n, (project, run_id, revision, policy, junit, day) in enumerate(cases):
            query = native.python('-m', 'coverwhy_service_scoped', '--db', self.dir / 'evidence.db',
                                  '--allow-project', project, '--allow-repository', 'fixtures',
                                  'run', '--run-id', run_id, cwd=self.dir)
            self.assertEqual(query.returncode, 0, query.stderr)
            path = self.dir / f'query-{n}.json'
            raw = query.stdout.encode('ascii')
            path.write_bytes(raw)
            item = json.loads(raw)['items'][0]
            self.assertEqual(item['gate'], 'passed')
            self.assertEqual(item['digest'], pins[project, run_id])
            expected, units = native.oracle.read_report(native.FIXTURES / 'out' / revision / report, 'coverage-py')
            total, = [scope for scope in item['scopes'] if scope['name'] == 'total']
            self.assertEqual((total['covered'], total['measured']), native.oracle.totals(expected, units)['lines'])
            self.assertFalse(item['shared_sources'])
            self.assertEqual(item['tests']['state'], 'observed')
            self.assertGreater(item['tests']['passed'], 0)
            self.assertEqual(item['tests']['failed'], 0)
            args.append(['--service-run', project, 'fixtures', 'main', native.COMMITS[revision], run_id,
                         'total', pins[project, run_id], hashlib.sha256(raw).hexdigest(), path])
            items.append(item)
        for i, expected_roles in ((0, {'policy-report'}), (2, {'junit-report'}), (4, set())):
            one, two = (set((source['role'], source['sha256']) for source in item['sources'])
                        for item in items[i:i+2])
            self.assertNotEqual(one, two)
            self.assertEqual({role for role, _ in one & two}, expected_roles)
        return args, items

    def test_actual_scoped_portfolio_refuses_partial_source_reuse_but_keeps_control(self):
        args, _ = self.inputs()
        out = self.dir / 'portfolio.html'
        completed = run_dashboard(self.dir, *(arg for row in args for arg in row),
                                  '--service-portfolio', '--output', out)
        self.assertEqual(completed.returncode, 0, completed.stderr)
        page = out.read_text()
        self.assertEqual(page.count('Withheld:'), 2)
        self.assertIn('overlapping selected policy-report commitment', page)
        self.assertIn('overlapping selected JUnit-report commitment', page)
        self.assertEqual(page.count('+8 covered; +8 measured'), 1)
        self.assertEqual(page.count('eligible for selected count comparison'), 2)
        self.assertIn('not proof of execution or authorization', page)
        self.assertIn('24 / 27 lines', page)
        self.assertIn('16 / 19 lines', page)
        self.assertIn('A saved query may remain available after a capability is revoked', page)
        self.assertIn('Identical saved report bytes may recur in independent executions', page)
        for index, expected in ((0, 'policy-report'), (2, 'JUnit-report')):
            target = self.dir / f'history-{index}.html'
            query = run_dashboard(self.dir, *(arg for row in args[index:index+2] for arg in row),
                                  '--service-history', '--output', target)
            self.assertEqual(query.returncode, 0, query.stderr)
            html = target.read_text()
            self.assertEqual(html.count('Withheld:'), 1)
            self.assertIn(f'overlapping selected {expected} commitment', html)
            self.assertNotIn('percentage points', html)
            self.assertIn('A saved query may remain available after a capability is revoked', html)


if __name__ == '__main__':
    unittest.main()
