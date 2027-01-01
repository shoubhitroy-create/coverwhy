"""Ordinary native shard inventory and baseline receipt checks."""
import hashlib
import importlib.util
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest

ROOT = Path(__file__).resolve().parent


def native_json_file(report, source):
    """Find the one expected producer path using the native OS's separators."""
    files = json.loads(report.read_bytes())["files"]
    matches = [row for name, row in files.items() if Path(name) == Path(source)]
    if len(matches) != 1:
        raise AssertionError(f"expected one native file {source!r}; got {list(files)}")
    return matches[0]


class NativeRequiredShards(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.env = {**os.environ, 'PYTHONPATH': str(ROOT), 'PYTHONDONTWRITEBYTECODE': '1',
                    'GOTOOLCHAIN': 'local', 'GOPROXY': 'off', 'GOSUMDB': 'off'}

    def run_tool(self, args, rc=0):
        proc = subprocess.run(list(map(str, args)), cwd=self.root, env=self.env,
                              capture_output=True, text=True, timeout=90)
        self.assertEqual(proc.returncode, rc, proc.stdout + proc.stderr)
        return proc

    def write(self, name, body):
        p = self.root / name
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(body, encoding='utf-8')
        return p

    def config(self, fmt='coverage-py', expect=True):
        flag = {'format': fmt, 'reports': ['one.out', 'two.out'], 'project': {'min': '100'}}
        if expect:
            flag['expected_reports'] = 2
        return {'schema_version': 1, 'flags': {'suite': flag}, 'project': {'min': '100'},
                'ignore': ['vendor/**'], 'components': {'application': {'paths': ['src/**'],
                'flags': ['suite'], 'project': {'min': '100'}}}}

    def check(self, cfg, rc, *args):
        self.write('coverwhy.json', json.dumps(cfg))
        proc = self.run_tool([sys.executable, '-B', '-m', 'coverwhy_policy', '--config',
                              'coverwhy.json', '--json', *args], rc)
        return json.loads(proc.stdout) if proc.stdout else proc.stderr

    def python_reports(self, fmt='coverage-py'):
        if importlib.util.find_spec('coverage') is None:
            self.skipTest('native coverage.py unavailable')
        for name in ('src/one', 'src/two', 'vendor/three'):
            self.write(name + '.py', 'VALUE = 1\n')
        self.write('run.py', 'from src import one,two\nfrom vendor import three\n')
        self.run_tool([sys.executable, '-m', 'coverage', 'run', '--source=src,vendor', 'run.py'])
        def export(path, target):
            self.run_tool([sys.executable, '-m', 'coverage', 'json' if fmt=='coverage-py' else 'lcov',
                           '--include='+path, '-o', target])
        export('src/one.py', 'one.out')
        export('src/two.py', 'two.out')
        export('vendor/three.py', 'ignored.out')
        self.write('run.py', 'from src import one\n')
        # Mark src as a package so unexecuted files are discovered by both producers.
        self.write('src/__init__.py', '')
        self.run_tool([sys.executable, '-m', 'coverage', 'run', '--source=src', 'run.py'])
        export('src/two.py', 'zero-hit.out')

    def assert_incomplete(self, result):
        self.assertTrue(result['checks'])
        self.assertTrue(all(c['status']=='inconclusive' for c in result['checks']), result['checks'])
        self.assertTrue(any('two.out' in p['reason'] for p in result['problems']), result['problems'])

    def test_native_ignored_json_and_zero_hit_shard(self):
        self.python_reports()
        cfg = self.config()
        result = self.check(cfg, 0)
        self.assertEqual((result['scopes']['total']['covered'],result['scopes']['total']['measured']),(2,2))
        shutil.copyfile(self.root/'ignored.out', self.root/'two.out')
        got = self.check(cfg, 1, '--save-snapshot', 'incomplete.json')
        self.assert_incomplete(got)
        self.assertFalse(json.loads((self.root/'incomplete.json').read_text())['complete'])
        # An actually measured zero-hit file differs from an empty eligible shard.
        shutil.copyfile(self.root/'zero-hit.out', self.root/'two.out')
        raw=native_json_file(self.root/'two.out', 'src/two.py')
        self.assertEqual((raw['summary']['covered_lines'],raw['summary']['num_statements']),(0,1))
        got=self.check(cfg,1)
        self.assertTrue(all(c['status']=='fail' for c in got['checks']))
        self.assertEqual((got['scopes']['total']['covered'],got['scopes']['total']['measured']),(1,2))

    def test_native_ignored_lcov_without_explicit_count(self):
        self.python_reports('lcov')
        cfg=self.config('lcov',False)
        self.check(cfg,0)
        shutil.copyfile(self.root/'ignored.out',self.root/'two.out')
        self.assert_incomplete(self.check(cfg,1))
        shutil.copyfile(self.root/'zero-hit.out',self.root/'two.out')
        got=self.check(cfg,1)
        self.assertEqual((got['scopes']['total']['covered'],got['scopes']['total']['measured']),(1,2))
        self.assertTrue(all(c['status']=='fail' for c in got['checks']))

    def test_native_go_zero_statement_shard(self):
        go=shutil.which('go')
        if not go:
            self.skipTest('native Go unavailable')
        version=self.run_tool([go,'version']).stdout
        if not version.startswith('go version go'):
            self.skipTest('native Go unavailable')
        self.write('go.mod','module example.com/shards\n\ngo 1.20\n')
        self.write('src/work/calc.go','package work\nfunc Answer() int { return 1 }\n')
        self.write('src/work/calc_test.go','package work\nimport "testing"\nfunc TestA(t *testing.T) { if Answer()!=1 { t.Fatal("bad") } }\n')
        self.write('src/empty/empty.go','package empty\nfunc Empty() {}\n')
        self.write('src/empty/empty_test.go','package empty\nimport "testing"\nfunc TestE(t *testing.T) { Empty() }\n')
        self.run_tool([go,'test','-coverprofile=one.out','./src/work'])
        self.run_tool([go,'test','-coverprofile=two.out','./src/empty'])
        self.assertRegex((self.root/'two.out').read_text(),r' 0 [0-9]+\n')
        self.assert_incomplete(self.check(self.config('go'),1))

    def test_native_snapshot_exact_byte_pin(self):
        self.python_reports()
        cfg=self.config()
        git=shutil.which('git')
        if not git:
            self.skipTest('native Git unavailable')
        self.run_tool([git,'init','-q'])
        self.run_tool([git,'add','src','vendor','run.py'])
        self.run_tool([git,'-c','user.name=Controlled fixture','-c','user.email=fixture@example.invalid',
                       'commit','-qm','baseline source'])
        commit=self.run_tool([git,'rev-parse','HEAD']).stdout.strip()
        self.check(cfg,0,'--save-snapshot','base.json','--commit',commit)
        raw=(self.root/'base.json').read_bytes()
        sha=hashlib.sha256(raw).hexdigest()
        self.check(cfg,0,'--baseline','base.json','--expect-baseline-commit',commit,
                   '--expect-baseline-sha256',sha)
        # A differently formatted but semantically identical receipt must be
        # usable with the old default and identified separately when pinned.
        self.write('base-pretty.json',json.dumps(json.loads(raw),indent=2))
        self.check(cfg,0,'--baseline','base-pretty.json','--expect-baseline-commit',commit)
        error=self.check(cfg,2,'--baseline','base-pretty.json','--expect-baseline-sha256',sha)
        self.assertIn('baseline snapshot SHA-256 mismatch',error)
        shutil.copyfile(self.root/'zero-hit.out', self.root/'two.out')
        self.check(cfg,1,'--save-snapshot','base-second-run.json','--commit',commit)
        self.assertEqual(json.loads((self.root/'base-second-run.json').read_text())['commit'],commit)
        self.assertIn('baseline snapshot SHA-256 mismatch',self.check(cfg,2,
                      '--baseline','base-second-run.json','--expect-baseline-commit',commit,
                      '--expect-baseline-sha256',sha))
        self.assertIn('requires --baseline',self.check(cfg,2,'--expect-baseline-sha256',sha))
        self.assertIn('lowercase SHA-256',self.check(cfg,2,'--baseline','base.json','--expect-baseline-sha256',sha.upper()))


if __name__=='__main__':
    unittest.main()
