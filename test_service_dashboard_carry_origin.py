"""Actual local carryforward policy → saved service aggregate → offline dashboard."""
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

import coverwhy_service_contract as contract

ROOT = Path(__file__).resolve().parent
EXAMPLE = ROOT / 'examples' / 'aggregate-service' / 'project'
BASE, HEAD = '1' * 40, '2' * 40


class CarryOriginTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.work = Path(temporary.name).resolve()
        self.env = {**os.environ, 'PYTHONPATH': str(ROOT), 'PYTHONDONTWRITEBYTECODE': '1'}

    def call(self, module, *args, expected=0):
        result = subprocess.run([sys.executable, '-m', module, *map(str, args)], cwd=self.work,
                                env=self.env, capture_output=True, timeout=60)
        self.assertEqual(result.returncode, expected, result.stderr.decode())
        return result.stdout

    def records(self):
        project = self.work / 'project'
        shutil.copytree(EXAMPLE, project)
        cfg, snapshot = project / 'coverwhy.json', self.work / 'base.json'
        baseline = self.call('coverwhy_policy', '--config', cfg, '--commit', BASE,
                             '--save-snapshot', snapshot, '--json')
        (project / 'integration.info').unlink()
        carried = self.call('coverwhy_policy', '--config', cfg, '--commit', HEAD,
                            '--baseline', snapshot, '--json', expected=1)
        junit = (project / 'junit.xml').read_bytes()
        specs = [('repo-one', 'run-base', BASE, 1, baseline, 0, [junit]),
                 ('repo-one', 'run-carried', HEAD, 2, carried, 1, []),
                 ('repo-two', 'run-neighbor', BASE, 1, baseline, 0, [junit])]
        db = self.work / 'evidence.sqlite'
        self.call('coverwhy_service', 'init', '--db', db)
        args = []
        for index, (repo, run, commit, day, report, code, tests) in enumerate(specs):
            evidence = contract.build_evidence(
                policy_report=report, policy_exit=code, mode='strict', junit_reports=tests,
                identity={'project': 'calc', 'repository': repo, 'branch': 'main',
                          'commit': commit, 'run_id': run}, observed_at=f'2026-01-{day:02d}T00:00:00Z',
                native={'status': 'passed', 'exit_code': 0},
                shards={'state': 'unknown' if code else 'complete',
                        'expected': None if code else 2, 'received': 1 if code else 2})
            saved = self.work / f'evidence-{index}.json'
            saved.write_bytes(contract.canonical(evidence))
            ingested = json.loads(self.call('coverwhy_service', 'ingest', '--db', db, saved))
            self.assertEqual(ingested['counts']['stored'], 1)
            raw = self.call('coverwhy_service', 'query', 'run', '--db', db, '--project', 'calc',
                            '--repository', repo, '--run-id', run)
            query = self.work / f'query-{index}.json'
            query.write_bytes(raw)
            item = json.loads(raw)['items'][0]
            scope, = [row for row in item['scopes'] if row['name'] == 'flag:integration']
            self.assertEqual(item['digest'], contract.evidence_digest(evidence))
            if code:
                self.assertEqual((scope['state'], scope['carried_from'], scope['covered'], scope['measured'],
                                  item['gate']), ('carried', BASE, None, None, 'policy_inconclusive'))
            else:
                self.assertEqual(scope['state'], 'observed')
                self.assertIsNone(scope['carried_from'])
                self.assertIsNotNone(scope['measured'])
            args.append(['--service-run', 'calc', repo, 'main', commit, run, 'flag:integration',
                         item['digest'], hashlib.sha256(raw).hexdigest(), query])
        return args

    def dashboard(self, args, name, *, labels=False, mode=None):
        target = self.work / f'{name}.html'
        flat = [value for row in args for value in row]
        self.call('coverwhy_team_dashboard', *flat, *((mode,) if mode else ()),
                  *(( '--show-labels',) if labels else ()), '--output', target)
        return target, target.read_text()

    def test_saved_carried_origin_in_card_history_and_portfolio(self):
        args = self.records()
        expected = 'Saved carried-forward origin commit: ' + BASE + '.'
        hidden = 'Saved carried-forward origin recorded.'
        private_targets = []
        for labels in (False, True):
            note = expected if labels else hidden
            for name, rows, mode in (('card', args[1:2], None),
                                     ('history', args[:2], '--service-history'),
                                     ('portfolio', args, '--service-portfolio')):
                target, text = self.dashboard(rows, f'{name}-{labels}', labels=labels, mode=mode)
                private_targets.append((target, labels, name))
                self.assertIn(note, text)
                self.assertIn('carried; no current measured counts.', text)
                self.assertIn('policy_inconclusive', text)
                self.assertNotIn('0 / 0 lines', text)
                self.assertIn('<th scope="row">Selected coverage</th>', text)
                if not labels:
                    self.assertNotIn(BASE, text)
                    self.assertNotIn(HEAD, text)
                if mode == '--service-history':
                    history = text.split('id="service-history"', 1)[1].split('</table>', 1)[0]
                    carried_row = next(row for row in history.split('</tr>') if 'href="#service-run-2"' in row)
                    self.assertIn(note, carried_row)
                    self.assertIn('No current measured counts.', carried_row)
                    self.assertIn('Withheld:', carried_row)
                    self.assertIn('carried coverage (gap)', carried_row)
                    self.assertNotIn('percentage points', carried_row)
                    self.assertIn('<th scope="col">Saved coverage</th>', history)
                elif mode == '--service-portfolio':
                    summary = text.split('id="service-portfolio"', 1)[1].split('</table>', 1)[0]
                    row = next(row for row in summary.split('</tr>') if 'href="#service-run-2"' in row)
                    self.assertIn(note, row)
                    self.assertIn('carried; no current measured counts.', row)
                    self.assertIn('<th scope="col">Saved coverage</th>', summary)
                else:
                    self.assertRegex(text, re.escape('<th scope="row">Selected coverage</th><td>') +
                                     r'[^<]*' + re.escape(note))
        # Explicit optional browser evidence; no remote navigation or script.
        browser_path = os.environ.get('COVERWHY_CARRY_ORIGIN_BROWSER')
        if not browser_path:
            return
        from playwright.sync_api import sync_playwright
        with sync_playwright() as pw:
            browser = pw.chromium.launch(executable_path=browser_path, args=['--no-sandbox'])
            try:
                for target, labels, name in private_targets:
                    for width in (320, 1100):
                        page = browser.new_page(viewport={'width': width, 'height': 720})
                        requests, errors = [], []
                        page.on('request', lambda req: requests.append(req.url))
                        page.on('pageerror', lambda error: errors.append(str(error)))
                        page.route('http://**', lambda route: route.abort())
                        page.route('https://**', lambda route: route.abort())
                        page.goto(target.as_uri())
                        self.assertLessEqual(page.evaluate('document.documentElement.scrollWidth'), width)
                        self.assertEqual(page.locator('script').count(), 0)
                        visible_note = expected if labels else hidden
                        self.assertGreaterEqual(page.get_by_text(visible_note, exact=False).count(), 1)
                        table = page.get_by_role('table').filter(has_text=visible_note).first
                        self.assertTrue(table.is_visible())
                        self.assertTrue(table.get_by_role('rowheader').first.is_visible())
                        region = table.locator('..')
                        self.assertEqual(region.get_attribute('role'), 'region')
                        region.focus()
                        self.assertTrue(region.evaluate('e => e===document.activeElement'))
                        if width == 320:
                            self.assertTrue(region.evaluate('e => {e.scrollLeft=80;return e.scrollLeft>0}'))
                        self.assertEqual(requests, [target.as_uri()])
                        self.assertFalse(errors)
                        self.assertEqual(BASE in page.locator('body').inner_text(), labels)
                        print(json.dumps({'carry_origin':name,'labels':labels,'viewport':width,
                                          'requests':len(requests),'errors':len(errors)}),flush=True)
                        page.close()
            finally:
                browser.close()


if __name__ == '__main__':
    unittest.main()
