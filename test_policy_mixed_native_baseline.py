"""Actual Go statements and Python line evidence keep baseline scores separate."""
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


class MixedNativeBaseline(unittest.TestCase):
    def setUp(self):
        if importlib.util.find_spec('coverage') is None:
            self.skipTest('native coverage.py unavailable')
        go = shutil.which('go')
        if not go:
            self.skipTest('native Go unavailable')
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.env = {**os.environ, 'PYTHONPATH': str(ROOT), 'PYTHONDONTWRITEBYTECODE': '1',
                    'GOTOOLCHAIN': 'local', 'GOPROXY': 'off', 'GOSUMDB': 'off'}
        version = self.run_tool([go, 'version']).stdout
        if not version.startswith('go version go'):
            self.skipTest('genuine Go unavailable')
        self.go = go
        self.write('go.mod', 'module example.com/mixed\n\ngo 1.20\n')
        self.write('goapp/pick.go', 'package goapp\nfunc Pick(flag bool) int {\n if flag { return 1 }; return 2\n}\n')
        self.write('goapp/pick_test.go', 'package goapp\nimport "testing"\n'
                   'func TestTrue(t *testing.T) { if Pick(true)!=1 { t.Fatal("bad") } }\n'
                   'func TestFalse(t *testing.T) { if Pick(false)!=2 { t.Fatal("bad") } }\n')
        self.write('pyapp/pick.py', 'def pick(flag):\n    if flag:\n        return 1\n    return 2\n')
        self.write('run.py', 'from pyapp.pick import pick\nassert pick(True)==1\n')
        self.native('before', both=False)
        self.write('run.py', 'from pyapp.pick import pick\nassert pick(True)==1 and pick(False)==2\n')
        self.native('after', both=True)
        self.select('before')

    def run_tool(self, args, rc=0):
        done = subprocess.run(list(map(str, args)), cwd=self.root, env=self.env,
                              capture_output=True, text=True, check=False, timeout=90)
        self.assertEqual(done.returncode, rc, done.stdout + done.stderr)
        return done

    def write(self, name, body):
        p = self.root / name
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(body, encoding='utf-8')
        return p

    def native(self, label, *, both):
        self.run_tool([self.go, 'test', '-run', '^Test' if both else '^TestTrue$',
                       '-coverprofile='+label+'.out', './goapp'])
        self.run_tool([sys.executable, '-m','coverage','run','--source=pyapp','run.py'])
        self.run_tool([sys.executable, '-m','coverage','json','-o',label+'.json'])
        go = (self.root/(label+'.out')).read_text().splitlines()[1:]
        counts = [(int(row.split()[-2]), int(row.split()[-1])) for row in go]
        self.assertEqual((sum(n for n,h in counts if h>0),sum(n for n,h in counts)),(3 if both else 2,3))
        py=json.loads((self.root/(label+'.json')).read_text())['totals']
        self.assertEqual((py['covered_lines'],py['num_statements']),(4 if both else 3,4))

    def select(self,label):
        shutil.copyfile(self.root/(label+'.out'),self.root/'go.out')
        shutil.copyfile(self.root/(label+'.json'),self.root/'py.json')

    @staticmethod
    def config(*, mixed=True, total=True):
        gate={'max_drop_pp':'0'}
        flags={'python':{'format':'coverage-py','reports':['py.json'],'project':gate}}
        comps={'python':{'paths':['pyapp/**'],'flags':['python'],'project':gate}}
        if mixed:
            flags['go']={'format':'go','reports':['go.out'],'project':gate}
            comps['go']={'paths':['goapp/**'],'flags':['go'],'project':gate}
            comps['mixed']={'paths':['goapp/**','pyapp/**'],'flags':['go','python']}
            comps['mixed-paths']={'paths':['goapp/**','pyapp/**']}
            if total:
                comps['mixed']['project']=gate
                comps['mixed-paths']['project']=gate
        return {'schema_version':1,'flags':flags,'components':comps,**({'project':gate} if total else {})}

    def check(self,cfg,rc,*args):
        self.write('coverwhy.json',json.dumps(cfg))
        done=self.run_tool([sys.executable,'-B','-m','coverwhy_policy','--config','coverwhy.json','--json',*args],rc)
        return json.loads(done.stdout)

    @staticmethod
    def rows(report):
        return {x['scope']:x for x in report['checks'] if x['rule']=='max_drop_pp'}

    def test_native_mixed_baseline_never_invents_a_combined_percentage(self):
        cfg=self.config()
        self.check(cfg,1,'--save-snapshot','base.json')
        self.assertTrue(json.loads((self.root/'base.json').read_text())['complete'])
        self.select('after')
        report=self.check(cfg,1,'--baseline','base.json')
        rows=self.rows(report)
        for name in ('total','component:mixed','component:mixed-paths'):
            self.assertEqual(rows[name]['status'],'inconclusive')
            self.assertIsNone(rows[name]['actual'])
            self.assertIsNone(rows[name]['baseline'])
            self.assertIsNone(report['scopes'][name]['percent'])
        for name,expected,delta in [('go','66.66','-33.334'),('python','75.00','-25.000')]:
            for prefix in ('flag:','component:'):
                row=rows[prefix+name]
                self.assertEqual((row['status'],row['baseline'],row['actual']),('pass',expected,delta))
        # Keep independent language-specific gates, omit the nonsensical mixed
        # total gate; unchanged measurement identity permits the same baseline.
        report=self.check(self.config(total=False),0,'--baseline','base.json')
        self.assertTrue(all(c['status']=='pass' for c in report['checks']))
        self.assertEqual(report['scopes']['total']['status'],'mixed_units')

    def test_native_same_unit_baseline_preserves_exact_relative_score(self):
        cfg=self.config(mixed=False)
        self.select('after')
        self.check(cfg,1,'--save-snapshot','line-base.json')
        self.select('before')
        report=self.check(cfg,1,'--baseline','line-base.json')
        for name,row in self.rows(report).items():
            self.assertEqual((row['status'],row['baseline'],row['actual']),('fail','100.00','25.000'),name)
