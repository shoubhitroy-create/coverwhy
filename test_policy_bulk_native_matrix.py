"""Actual local native multi-language fixture: project units, shards and metric families."""
from fractions import Fraction
import importlib.util
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest

import test_policy_mixed_native_aggregation as mixed_fixture

ROOT = Path(__file__).resolve().parent
JS = 'export function pick(flag) {\n  if (flag) {\n    return 1;\n  }\n  return 2;\n}\n'
PY = 'def pick(flag):\n    if flag:\n        return 1\n    return 2\n'
GO = 'package goapp\nfunc Pick(flag bool) int {\n if flag { return 1 }; return 2\n}\n'


def percent(c, n):
    # Display/threshold oracle uses native count integers and exact arithmetic,
    # not CoverWhy's formatted output, or its internal parsing/evaluation.
    k = c*10000//n
    return f'{k//100}.{k%100:02}'


def _count_lcov(path, total, hit):
    values = {key: [] for key in (total, hit)}
    for line in path.read_text().splitlines():
        k, _, v = line.partition(':')
        if k in values:
            values[k].append(int(v))
    return sum(values[hit]), sum(values[total])


class NativeMatrix(unittest.TestCase):
    def setUp(self):
        if importlib.util.find_spec('coverage') is None:
            self.skipTest('native coverage.py unavailable')
        self.node = shutil.which('node')
        self.go = shutil.which('go')
        if not self.node or not self.go:
            self.skipTest('native Node and Go required')
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name).resolve()
        self.env = {**os.environ, 'PYTHONPATH':str(ROOT), 'PYTHONDONTWRITEBYTECODE':'1',
                    'GOTOOLCHAIN':'local','GOPROXY':'off','GOSUMDB':'off',
                    'GIT_AUTHOR_NAME':'Controlled fixture','GIT_COMMITTER_NAME':'Controlled fixture',
                    'GIT_AUTHOR_EMAIL':'fixture@example.invalid','GIT_COMMITTER_EMAIL':'fixture@example.invalid'}
        if not self.run_tool([self.node,'--version']).stdout.startswith('v24.'):
            self.skipTest('native Node v24 LCOV fixture')
        if not self.run_tool([self.go,'version']).stdout.startswith('go version go'):
            self.skipTest('native Go compiler required')
        self.write('js/src/pick.mjs',JS)
        self.write('cw_native_matrix_python/pick.py',PY)
        self.write('go.mod','module example.com/bulk\n\ngo 1.20\n')
        self.write('goapp/pick.go',GO)
        self.write('goapp/pick_test.go','package goapp\nimport "testing"\n'
                   'func TestTrue(t *testing.T) { if Pick(true)!=1 { t.Fatal("bad") } }\n'
                   'func TestFalse(t *testing.T) { if Pick(false)!=2 { t.Fatal("bad") } }\n')
        self.generate()

    def write(self,name,text):
        p=self.root/name;p.parent.mkdir(parents=True,exist_ok=True);p.write_text(text,encoding='utf-8');return p

    def run_tool(self,args,rc=0):
        p=subprocess.run(list(map(str,args)),cwd=self.root,env=self.env,capture_output=True,text=True,check=False,timeout=90)
        self.assertEqual(p.returncode,rc,(args,p.stdout,p.stderr));return p

    def native_js(self,name,value):
        self.write('js/pick.test.mjs','import test from "node:test";\nimport assert from "node:assert/strict";\n'
                   'import {pick} from "./src/pick.mjs";\n'+f'test("pick",()=>assert.equal(pick({str(value).lower()}),{1 if value else 2}));\n')
        self.run_tool([self.node,'--test','--experimental-test-coverage','--test-coverage-include=js/src/*.mjs',
                       '--test-reporter=lcov','--test-reporter-destination='+name+'.info','--test-reporter=tap',
                       '--test-reporter-destination='+name+'.tap','js/pick.test.mjs'])
        path=self.root/(name+'.info')
        line=_count_lcov(path,'LF','LH');branch=_count_lcov(path,'BRF','BRH');functions=_count_lcov(path,'FNF','FNH')
        summary=next(line for line in (self.root/(name+'.tap')).read_text().splitlines() if 'all files' in line)
        columns=[x.strip() for x in summary.split('|')][1:4]
        # Native reporter rounds to nearest rather than CoverWhy's floor, so
        # compare equivalent exact producer totals within half a hundredth.
        for actual,(c,n) in zip(columns,(line,branch,functions)):
            self.assertLessEqual(abs(Fraction(actual)-Fraction(100*c,n)),Fraction(1,200))
        return line,branch,functions

    def generate(self):
        self.js=self.native_js('js-true',True);self.js_other=self.native_js('js-false',False)
        self.assertEqual(self.js,((5,6),(2,3),(1,1)))
        self.write('run.py','from cw_native_matrix_python.pick import pick\nassert pick(True)==1\n')
        self.run_tool([sys.executable,'-m','coverage','run','--branch','--source=cw_native_matrix_python','run.py'])
        self.run_tool([sys.executable,'-m','coverage','json','-o','py-true.json'])
        p=json.loads((self.root/'py-true.json').read_text())['totals']
        self.py=(p['covered_lines'],p['num_statements']);self.py_branch=(p['covered_branches'],p['num_branches'])
        self.assertEqual((self.py,self.py_branch),((3,4),(1,2)))
        self.run_tool([self.go,'test','-run','^TestTrue$','-coverprofile=go-true.out','./goapp'])
        rows=[(int(r.split()[-2]),int(r.split()[-1])) for r in (self.root/'go-true.out').read_text().splitlines()[1:]]
        self.go_count=(sum(n for n,h in rows if h>0),sum(n for n,h in rows));self.assertEqual(self.go_count,(2,3))

    def check(self,cfg,rc,*args):
        self.write('coverwhy.json',json.dumps(cfg));p=self.run_tool([sys.executable,'-B','-m','coverwhy_policy','--config','coverwhy.json','--json',*args],rc)
        return json.loads(p.stdout)

    def test_native_known_mixed_branch_family_is_not_a_gate(self):
        gate={'branches':{'project':{'min':'60'}}}
        cfg={'schema_version':1,'flags':{'js':{'format':'lcov','reports':['js-true.info'],**gate},
                                        'py':{'format':'coverage-py','reports':['py-true.json'],'branches':{'project':{'min':'50'}}}},
             'components':{'both':{'paths':['js/**','cw_native_matrix_python/**'],'flags':['js','py'],**gate}},**gate}
        got=self.check(cfg,1)
        rows={r['scope']:r for r in got['checks']}
        for name in ('total','component:both'):
            self.assertEqual(rows[name]['status'],'inconclusive');self.assertIsNone(rows[name]['actual'])
            observed=got['scopes'][name]['metrics']['branches']['project']
            self.assertEqual((observed['covered'],observed['measured'],observed['percent']),(0,0,None))
        for name,value in [('flag:js','66.66'),('flag:py','50.00')]:
            self.assertEqual((rows[name]['status'],rows[name]['actual']),('pass',value))
        self.assertIn('different report format families',json.dumps(got['problems']))
        del cfg['branches'];del cfg['components']['both']['branches']
        got=self.check(cfg,0);self.assertEqual(got['scopes']['total']['percent'],percent(8,10))
        self.assertTrue(all(x['status']=='pass' for x in got['checks']))

    def test_native_partial_vs_whole_carried_flag_and_line_union(self):
        git=shutil.which('git')
        if not git:
            self.skipTest('native Git unavailable')
        self.run_tool([git,'init','-q']);self.run_tool([git,'add','js/src','cw_native_matrix_python','goapp','go.mod']);self.run_tool([git,'commit','-qm','base'])
        commit=self.run_tool([git,'rev-parse','HEAD']).stdout.strip()
        cfg={'schema_version':1,'flags':{'js':{'format':'lcov','reports':['js-true.info','js-false.info'],'expected_reports':2,'carryforward':True,'project':{'min':'100'}},
                                        'py':{'format':'coverage-py','reports':['py-true.json'],'project':{'min':'75'}},
                                        'go':{'format':'go','reports':['go-true.out'],'project':{'min':'66.66'}}},
             'components':{'lines':{'paths':['js/**','cw_native_matrix_python/**'],'flags':['js','py'],'project':{'min':'90'}}}}
        got=self.check(cfg,0,'--commit',commit,'--save-snapshot','base.json')
        self.assertEqual((got['scopes']['component:lines']['covered'],got['scopes']['component:lines']['measured']),(9,10))
        self.assertEqual(got['scopes']['total']['status'],'mixed_units')
        self.assertTrue(json.loads((self.root/'base.json').read_text())['complete'])
        (self.root/'js-false.info').rename(self.root/'removed.info')
        got=self.check(cfg,1,'--baseline','base.json','--save-snapshot','partial.json')
        self.assertIsNone(got['flags']['js']['carried']);self.assertFalse(json.loads((self.root/'partial.json').read_text())['complete'])
        self.assertTrue(any('expected report is missing' in p['reason'] for p in got['problems']))
        (self.root/'js-true.info').rename(self.root/'removed-too.info')
        got=self.check(cfg,1,'--baseline','base.json','--save-snapshot','carried.json')
        self.assertEqual(got['flags']['js']['carried']['from_commit'],commit)
        self.assertEqual(got['flags']['js']['historical_reference_only']['percent'],'100.00')
        self.assertIsNone(got['scopes']['flag:js']['percent']);self.assertFalse(json.loads((self.root/'carried.json').read_text())['complete'])
        self.assertEqual(got['scopes']['flag:go']['percent'],'66.66')
        self.assertEqual(got['scopes']['flag:py']['percent'],'75.00')

    def test_five_native_producer_project_partition(self):
        # Native fixtures are independently generated by actual Python, GCC,
        # and Java exporters, with asserted official producer summary counts.
        java=mixed_fixture.MixedNativePolicy();self.addCleanup(java.doCleanups);java.setUp()
        for rel in ('c/main.c','one/src/demo/Calc.java','two/src/demo/Calc.java','reports/c-true.json','reports/java-current.xml'):
            target=self.root/rel;target.parent.mkdir(parents=True,exist_ok=True);shutil.copyfile(java.root/rel,target)
        gcov=json.loads((self.root/'reports/c-true.json').read_text())['files'][0]
        c_count=(sum(r['count']>0 for r in gcov['lines']),len(gcov['lines']))
        java_count=mixed_fixture.line_count(self.root/'reports/java-current.xml')
        self.assertEqual((c_count,java_count),((5,6),(8,12)))
        counts={'js':self.js[0],'py':self.py,'c':c_count,'java':java_count,'go':self.go_count}
        flags={name:{'format':fmt,'reports':[path],'project':{'min':percent(*counts[name])}} for name,fmt,path in (
            ('js','lcov','js-true.info'),('py','coverage-py','py-true.json'),('c','gcov-json','reports/c-true.json'),
            ('java','jacoco-grouped','reports/java-current.xml'),('go','go','go-true.out'))}
        flags['java']['expected_groups']=mixed_fixture.GROUPS
        fixes=[p for p in mixed_fixture.FIXES if p['from']!='src/']
        names=['js','py','c','java'];m=sum(counts[k][0] for k in names);n=sum(counts[k][1] for k in names)
        cfg={'schema_version':1,'flags':flags,'path_fixes':fixes,'components':{'native-lines':{'paths':['**'],'flags':names,'project':{'min':percent(m,n)}}}}
        got=self.check(cfg,0)
        self.assertEqual(got['scopes']['total']['status'],'mixed_units')
        row=got['scopes']['component:native-lines'];self.assertEqual((row['covered'],row['measured'],row['percent']),(m,n,percent(m,n)))
        for k,(c,n) in counts.items():
            row=got['scopes']['flag:'+k];self.assertEqual((row['covered'],row['measured'],row['percent']),(c,n,percent(c,n)))
        self.assertTrue(all(x['status']=='pass' for x in got['checks']))
        # A strict upper boundary is checked against integer counts, not display.
        n=sum(counts[k][1] for k in names);higher=m*10000//n+1
        cfg['components']['native-lines']['project']['min']=f'{higher//100}.{higher%100:02}'
        got=self.check(cfg,1);self.assertEqual(next(x['status'] for x in got['checks'] if x['scope']=='component:native-lines'),'fail')
        cfg['components']['native-lines']['project']['min']=percent(m,n)
        flags['js']['functions']={'project':{'min':'100'}}
        flags['java']['functions']={'project':{'min':'66.66'}}
        cfg['components']['mixed-functions']={'paths':['js/**','one/**','two/**'],'flags':['js','java'],
                                              'functions':{'project':{'min':'0'}}}
        got=self.check(cfg,1)
        methods={x['scope']:x for x in got['checks'] if x['kind']=='function_project'}
        self.assertEqual(methods['component:mixed-functions']['status'],'inconclusive')
        self.assertIsNone(methods['component:mixed-functions']['actual'])
        self.assertEqual((methods['flag:js']['actual'],methods['flag:java']['actual']),('100.00','66.66'))
        self.assertIn('different report format families',json.dumps(got['problems']))
