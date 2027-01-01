"""Native and adversarial source-only line aggregation CLI controls."""
import importlib.util
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import unittest
from unittest.mock import patch

import coverwhy_line_aggregate as aggregate
from test_coverwhy_policy import Workspace
from test_branch_evidence import jacoco

HERE = Path(__file__).resolve().parent
HAS_COVERAGE = importlib.util.find_spec("coverage") is not None
NODE = os.environ.get("CW_LINE_NODE") or shutil.which("node")
GO = os.environ.get("CW_LINE_GO")
JAVA_ORACLE = os.environ.get("CW_LINE_JAVA_ORACLE")


def flag(fmt, *reports):
    return {"format": fmt, "reports": list(reports)}


def info(path, cells, branches=None):
    rows = [f"SF:{path}", *(f"DA:{n},{hit}" for n, hit in cells)]
    rows.extend((f"LF:{len(cells)}", f"LH:{sum(bool(hit) for _, hit in cells)}"))
    if branches is not None:
        rows.extend(f"BRDA:{line},{block},{bid},{hit}" for line, block, bid, hit in branches)
        rows.extend((f"BRF:{len(branches)}", f"BRH:{sum(hit > 0 for _,_,_,hit in branches)}"))
    return "\n".join(rows+['end_of_record'])+'\n'


class LineAggregate(Workspace):
    def setUp(self):
        super().setUp()
        self.write("src/a.js", "a()\nb()\nc()\n")
        self.write("a.info", info("src/a.js",[(1,1),(2,1),(3,0)],[(2,0,0,1),(2,0,1,0)]))

    def check(self, flags, *, code=0, **kwargs):
        p=self.write("manifest-config.json", json.dumps({"schema_version":1,"flags":flags,**kwargs}))
        command=f"import sys;sys.path.insert(0,{str(HERE)!r});import coverwhy_line_aggregate;sys.exit(coverwhy_line_aggregate.main())"
        r=subprocess.run([sys.executable,"-B","-I","-c",command,"--config",str(p)],cwd=self.root,
                         capture_output=True,timeout=30)
        self.assertEqual(r.returncode,code,(r.stdout,r.stderr))
        if code:
            self.assertFalse(r.stdout)
            self.assertNotIn(b"Traceback",r.stderr)
            return r.stderr
        self.assertFalse(r.stderr)
        return json.loads(r.stdout)

    def n(self,r): return r['line_subset']['native']
    def e(self,r): return r['line_subset']['experimental']

    def test_native_line_and_exact_partial_are_two_distinct_scores(self):
        r=self.check({'u':flag('lcov','a.info')})
        self.assertEqual((self.n(r)['covered'],self.n(r)['measured'],self.n(r)['percent']),(2,3,'66.66'))
        self.assertEqual(tuple(self.e(r)[k] for k in ('hit','partial','miss','unknown','percent')),(1,1,1,0,'33.33'))
        self.assertEqual(r['line_subset']['files'][0]['experimental']['partial_lines'],[2])

    def test_unavailable_branch_evidence_never_invents_partial_or_full_hit(self):
        self.write('a.info',info('src/a.js',[(1,1),(2,1),(3,0)]))
        r=self.check({'u':flag('lcov','a.info')})
        self.assertEqual(self.n(r)['percent'],'66.66')
        self.assertEqual(tuple(self.e(r)[k] for k in ('hit','partial','miss','unknown','percent')),(0,0,1,2,None))

    def test_compatible_same_format_shards_union_exact_line_and_outcome_identities(self):
        self.write('b.info',info('src/a.js',[(1,0),(2,1),(3,1)],[(2,0,0,0),(2,0,1,1)]))
        r=self.check({'u':flag('lcov','a.info'),'v':flag('lcov','b.info')})
        self.assertEqual((self.n(r)['covered'],self.n(r)['measured'],self.n(r)['percent']),(3,3,'100.00'))
        self.assertEqual(tuple(self.e(r)[k] for k in ('hit','partial','miss','unknown','percent')),(3,0,0,0,'100.00'))
        self.assertEqual(r,self.check({'v':flag('lcov','b.info'),'u':flag('lcov','a.info')}))

    def test_conflicting_same_format_line_universe_withheld(self):
        self.write('b.info',info('src/a.js',[(1,0),(2,1)],[(2,0,0,0),(2,0,1,1)]))
        r=self.check({'u':flag('lcov','a.info'),'v':flag('lcov','b.info')})
        self.assertEqual(r['inventory_status'],'inconclusive')
        self.assertEqual(self.n(r)['status'],'inconclusive')
        self.assertIsNone(self.n(r)['percent'])
        self.assertIsNone(self.e(r)['percent']);self.assertFalse(r['line_subset']['files'])

    def test_conflicting_exact_branch_ids_do_not_prove_an_improvement(self):
        self.write('b.info',info('src/a.js',[(1,0),(2,1),(3,1)],[(2,0,0,0),(2,0,2,1)]))
        r=self.check({'u':flag('lcov','a.info'),'v':flag('lcov','b.info')})
        self.assertEqual(self.n(r)['percent'],'100.00')
        self.assertEqual(self.e(r)['unknown'],3)
        self.assertIsNone(self.e(r)['percent'])

    def test_checksum_and_version_conflicts_withhold_native_line_subset(self):
        for first, second in (('AAAAAAAAAAAAAAAAAAAAAA','BBBBBBBBBBBBBBBBBBBBBB'),('AAAAAAAAAAAAAAAAAAAAAA','AAAAAAAAAAAAAAAAAAAAAA')):
            with self.subTest(checksums=(first,second)):
                a=info('src/a.js',[(1,1),(2,1),(3,0)]).replace('DA:1,1','DA:1,1,'+first)
                b=info('src/a.js',[(1,1),(2,0),(3,1)]).replace('DA:1,1','DA:1,1,'+second)
                if first==second:
                    a=a.replace('SF:src/a.js','SF:src/a.js\nVER:alpha')
                    b=b.replace('SF:src/a.js','SF:src/a.js\nVER:beta')
                self.write('a.info',a);self.write('b.info',b)
                r=self.check({'u':flag('lcov','a.info'),'v':flag('lcov','b.info')})
                self.assertIsNone(self.n(r)['percent'])
                self.assertEqual(r['inventory_status'],'inconclusive')

    def test_same_path_distinct_line_formats_are_not_counted_twice(self):
        self.write('p/A.java','class A { int a() {return 1;} }\n')
        self.write('j.xml',jacoco().decode())
        self.write('j.info',info('p/A.java',[(1,1)],[(1,0,0,1),(1,0,1,0)]))
        r=self.check({'j':flag('jacoco','j.xml'),'l':flag('lcov','j.info')})
        self.assertTrue(all(r['by_format'][k]['status']=='observed' for k in ('jacoco','lcov')))
        self.assertIsNone(self.n(r)['percent']);self.assertFalse(r['line_subset']['files'])
        self.assertIn('same_source_multiple_line_formats',{x['kind'] for x in r['issues']})

    def test_missing_required_report_blocks_line_and_experimental_score(self):
        r=self.check({'u':flag('lcov','a.info','absent.info')})
        self.assertEqual(self.n(r)['status'],'inconclusive');self.assertIsNone(self.n(r)['percent'])
        self.assertIsNone(self.e(r)['percent'])
        self.assertEqual(self.n(r)['measured'],3)

    def test_aggregate_only_java_counts_not_used_to_infer_partial(self):
        self.write('p/A.java','class A { int a() {return 1;} }\n')
        self.write('j.xml',jacoco().decode())
        r=self.check({'j':flag('jacoco','j.xml')})
        self.assertEqual(self.n(r)['percent'],'100.00')
        self.assertEqual(self.e(r)['unknown'],1);self.assertEqual(self.e(r)['partial'],0)
        self.assertIsNone(self.e(r)['percent'])

    def test_branch_on_unmeasured_or_missed_line_never_proves_partial(self):
        for branches in ([(3,0,0,1),(3,0,1,0)],[(2,0,0,1),(2,0,1,0)]):
            # Second fixture has no DA on the branch line.
            cells=[(1,1),(2,1),(3,0)] if branches[0][0]==3 else [(1,1),(3,0)]
            self.write('a.info',info('src/a.js',cells,branches))
            r=self.check({'u':flag('lcov','a.info')})
            self.assertIsNone(self.e(r)['percent']);self.assertEqual(self.e(r)['partial'],0)

    def test_verified_byte_adapter_refuses_partial_or_inconsistent_inventory(self):
        data={'u':{'logical-1':(self.root/'a.info').read_bytes()}}
        r=aggregate.aggregate_verified_reports(data,{'u':'lcov'},self.root,expected_counts={'u':1},inventory_complete=True)
        self.assertEqual(r,self.check({'u':flag('lcov','a.info')}))
        for c,complete in (({'u':1},False),({'u':2},True),({'v':1},True)):
            with self.subTest(c=c,complete=complete),self.assertRaises(aggregate.PreviewError):
                aggregate.aggregate_verified_reports(data,{'u':'lcov'},self.root,expected_counts=c,inventory_complete=complete)

    def test_policy_gate_discovery_and_carry_rejected_and_bounds_fail_closed(self):
        self.check({'u':flag('lcov','a.info')},code=2,project={'min':'0'})
        self.check({'u':{**flag('lcov','*.info'),'expected_reports':1}},code=2)
        self.check({'u':{**flag('lcov','a.info'),'carryforward':True}},code=2)
        p=self.write('manifest-config.json',json.dumps({'schema_version':1,'flags':{'u':flag('lcov','a.info')}}))
        with patch.object(aggregate,'MAX_CELLS',1),self.assertRaises(aggregate.PreviewError): aggregate.evaluate(p)
        with patch.object(aggregate,'MAX_REPORT_BYTES',2),self.assertRaises(aggregate.PreviewError): aggregate.evaluate(p)

    def test_reused_physical_report_cannot_be_two_flags(self):
        r=self.check({'u':flag('lcov','a.info'),'v':flag('lcov','a.info')})
        self.assertIsNone(self.n(r)['percent']);self.assertEqual(r['inventory_status'],'inconclusive')

    def produce_python(self):
        self.write('src/m.py','def choose(x):\n    if x:\n        return 1\n    return 0\n')
        env=dict(os.environ,COVERAGE_FILE=str(self.root/'.coverage'),PYTHONDONTWRITEBYTECODE='1')
        # Python 3.9 resolves the stdlib runpy module from disk. A fixture
        # named runpy.py shadows it before coverage can execute the workload.
        for name,truth in (('pyyes','True'),('pyno','False')):
            self.write('coverage_workload.py',f'from src.m import choose\nchoose({truth})\n')
            subprocess.run([sys.executable,'-B','-m','coverage','run','--branch','--include=src/m.py','coverage_workload.py'],cwd=self.root,env=env,capture_output=True,check=True)
            subprocess.run([sys.executable,'-B','-m','coverage','json','-o',name+'.json'],cwd=self.root,env=env,capture_output=True,check=True)
            if name=='pyyes':
                subprocess.run([sys.executable,'-B','-m','coverage','xml','-o','pyyes.xml'],cwd=self.root,env=env,capture_output=True,check=True)
        return {'py':flag('coverage-py','pyyes.json')}

    def produce_node(self):
        assert NODE
        self.write('src/m.mjs','export function choose(x) {\n  if (x) {\n    return 1;\n  } else {\n    return 0;\n  }\n}\n')
        self.write('test.mjs','import {test} from "node:test";\nimport assert from "node:assert/strict";\nimport {choose} from "./src/m.mjs";\ntest("yes",()=>assert.equal(choose(true),1));\n')
        subprocess.run([NODE,'--test','--experimental-test-coverage','--test-coverage-include=src/*.mjs',
                        '--test-reporter=lcov','--test-reporter-destination=node.info','--test-reporter=tap',
                        '--test-reporter-destination=node.tap','test.mjs'],cwd=self.root,capture_output=True,check=True)
        return {'js':flag('lcov','node.info')}

    def use_java(self):
        assert JAVA_ORACLE
        source=Path(JAVA_ORACLE)
        self.write('duplicate/Same.java',(source/'duplicate/Same.java').read_text())
        self.write('java.xml',(source/'true.xml').read_text())
        return {'java':flag('jacoco','java.xml')}

    def produce_go(self):
        assert GO
        self.write('go.mod','module example.org/lineprobe\n\ngo 1.20\n')
        self.write('g.go','package calc\nfunc Add(a,b int) int { return a+b }\nfunc Sub(a,b int) int { return a-b }\n')
        self.write('g_test.go','package calc\nimport "testing"\nfunc TestAdd(t *testing.T) { if Add(1,2)!=3 {t.Fail()} }\n')
        env=dict(os.environ,GOPROXY='off',GOSUMDB='off',GOTOOLCHAIN='local',GOMAXPROCS='2')
        subprocess.run([GO,'test','-coverprofile=go.out','./...'],cwd=self.root,env=env,capture_output=True,check=True,timeout=120)
        return {'go':flag('go','go.out')}

    @unittest.skipUnless(HAS_COVERAGE,'coverage.py offline runtime unavailable')
    def test_native_coverage_py_complementary_arcs_and_exact_partial_score(self):
        f=self.produce_python();r=self.check(f)
        self.assertEqual((self.n(r)['covered'],self.n(r)['measured'],self.n(r)['percent']),(3,4,'75.00'))
        self.assertEqual(tuple(self.e(r)[k] for k in ('hit','partial','miss','unknown','percent')),(2,1,1,0,'50.00'))
        f['other']=flag('coverage-py','pyno.json');r=self.check(f)
        self.assertEqual(self.n(r)['percent'],'100.00');self.assertEqual(self.e(r)['percent'],'100.00')

    @unittest.skipUnless(HAS_COVERAGE,'coverage.py offline runtime unavailable')
    def test_native_python_cobertura_aggregate_never_claims_exact_partial(self):
        self.produce_python()
        r=self.check({'xml':flag('cobertura','pyyes.xml')})
        self.assertEqual((self.n(r)['covered'],self.n(r)['measured']),(3,4))
        self.assertEqual(self.e(r)['unknown'],3);self.assertIsNone(self.e(r)['percent'])

    @unittest.skipUnless(NODE,'Node runtime unavailable')
    def test_real_node_native_lcov_exact_outcomes(self):
        f=self.produce_node();r=self.check(f)
        self.assertEqual(self.n(r)['status'],'observed')
        self.assertGreater(self.n(r)['measured'],0)
        self.assertGreater(self.e(r)['partial'],0)
        self.assertEqual(self.e(r)['unknown'],0)

    @unittest.skipUnless(JAVA_ORACLE,'retained actual JaCoCo exporter artifact not provided')
    def test_retained_native_jacoco_report_aggregate_only(self):
        r=self.check(self.use_java())
        self.assertEqual((self.n(r)['covered'],self.n(r)['measured']),(4,7))
        self.assertEqual(self.e(r)['unknown'],4);self.assertIsNone(self.e(r)['percent'])

    @unittest.skipUnless(GO,'trusted native Go toolchain not provided')
    def test_native_go_statement_partition_not_a_line_score(self):
        r=self.check(self.produce_go())
        self.assertEqual(r['by_format']['go']['unit'],'statements')
        self.assertEqual((r['by_format']['go']['covered'],r['by_format']['go']['measured']),(1,2))
        self.assertEqual(self.n(r)['status'],'not_applicable');self.assertIsNone(self.e(r)['percent'])
        self.assertEqual(r['line_subset']['excluded_statement_flags'],['go'])

    @unittest.skipUnless(HAS_COVERAGE and NODE and GO and JAVA_ORACLE,'full native fixture set not provided')
    def test_cross_language_native_line_subset_and_go_partition(self):
        python=self.produce_python();js=self.produce_node();java=self.use_java();go=self.produce_go()
        individual=[self.check(f) for f in (python,js,java)]
        r=self.check({**python,**js,**java,**go})
        self.assertEqual(self.n(r)['covered'],sum(self.n(x)['covered'] for x in individual))
        self.assertEqual(self.n(r)['measured'],sum(self.n(x)['measured'] for x in individual))
        self.assertEqual(r['by_format']['go']['measured'],2)
        self.assertFalse(r['line_subset']['all_selected_flags_are_line_formats'])
        self.assertIsNone(self.e(r)['percent']);self.assertGreater(self.e(r)['unknown'],0)
        self.assertEqual(r['inventory_status'],'complete')


if __name__=='__main__':unittest.main()
