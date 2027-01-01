"""Native checks for intentionally grouped JaCoCo metrics and GCC declarations."""
from pathlib import Path
import json
import os
import shutil
import subprocess
import unittest
import xml.etree.ElementTree as ET

import test_policy_gcov_json_native as gcov_fixture
import test_policy_jacoco_grouped_native as java_fixture

ROOT = Path(__file__).resolve().parent


class GroupedNativeMetrics(unittest.TestCase):
    def setUp(self):
        self.fixture = java_fixture.GroupedJacocoNative()
        self.addCleanup(self.fixture.doCleanups)
        self.fixture.setUp()
        self.root = self.fixture.root

    def counts(self, name, metric):
        row = next(c.attrib for c in ET.parse(self.root/name).getroot().findall('counter') if c.attrib['type']==metric)
        return int(row['covered']), int(row['covered'])+int(row['missed'])

    def test_grouped_native_metric_project_and_selected_components(self):
        for producer, branch, method in (('one.xml',(1,2),(2,3)),('two.xml',(1,2),(2,3)),('grouped.xml',(2,4),(4,6))):
            self.assertEqual(self.counts(producer,'BRANCH'),branch)
            self.assertEqual(self.counts(producer,'METHOD'),method)
        metrics={'branches': {'project': {'min':'50'}}, 'functions': {'project': {'min':'66.66'}}}
        cfg=self.fixture.config({**metrics,'components':{'one':{'paths':['one/**'],'flags':['modules'],**metrics},
                                                         'two':{'paths':['two/**'],'flags':['modules'],**metrics}}},
                                flags_extra=metrics)
        got=self.fixture.check(cfg,0)
        for name in ('total','component:one','component:two','flag:modules'):
            row=got['scopes'][name]['metrics']
            factor=2 if name in ('total','flag:modules') else 1
            self.assertEqual((row['branches']['project']['covered'],row['branches']['project']['measured']),(factor,2*factor))
            self.assertEqual((row['functions']['project']['covered'],row['functions']['project']['measured']),(2*factor,3*factor))
        self.assertTrue(all(c['status']=='pass' for c in got['checks']))
        got=self.fixture.check(self.fixture.config({'branches':{'project':{'min':'50.01'}},
                                                    'functions':{'project':{'min':'66.67'}}}),1)
        self.assertTrue(all(x['status']=='fail' for x in got['checks']))
        # A genuine one-module native grouped report and independent flat
        # report for a *different* mapped module share JaCoCo metric semantics.
        path=self.root/'harness/GroupedExport.java'
        text=path.read_text().replace('new String[] {"one", "two"}','new String[] {"one"}')
        path.write_text(text);self.fixture.javac('-cp',self.fixture.cli,'-d','harness','harness/GroupedExport.java')
        self.fixture.run_tool([self.fixture.java,'-cp',self.fixture.cli+os.pathsep+'harness','GroupedExport'])
        self.assertEqual((self.counts('grouped.xml','BRANCH'),self.counts('grouped.xml','METHOD')),((1,2),(2,3)))
        one='@group/one/one/@source/';two='@group/two/two/@source/'
        partial=self.fixture.config(metrics,flags_extra={'expected_groups':[one,two]})
        got=self.fixture.check(partial,1)
        self.assertTrue(all(c['status']=='inconclusive' for c in got['checks']))
        self.assertIn('missing 1',json.dumps(got['problems']))
        config=self.fixture.config(metrics,fixes=[java_fixture.MAPPING[0],{'from':'demo/','to':'two/src/demo/'}],
                                   flags_extra={'expected_groups':[one]})
        config['flags']['flat']={'format':'jacoco','reports':['two.xml']}
        got=self.fixture.check(config,0)
        self.assertEqual({c['kind']:c['actual'] for c in got['checks']},{'branch_project':'50.00','function_project':'66.66'})

    def test_grouped_native_patch_uses_real_distinct_source_paths(self):
        git=shutil.which('git')
        if not git:
            self.skipTest('native Git unavailable')
        cfg=self.fixture.config({'branches':{'patch':{'min':'50.01'}},'functions':{'patch':{'min':'100'}}})
        (self.root/'coverwhy.json').write_text(json.dumps(cfg))
        sources=[self.root/name/'src/demo/Calc.java' for name in ('one','two')]
        final=[p.read_text() for p in sources]
        for p,text in zip(sources,final):p.write_text(text.replace('if (flag)','if (!flag)'))
        self.fixture.run_tool([git,'init','-q']);self.fixture.run_tool([git,'add','coverwhy.json',*sources]);self.fixture.run_tool([git,'commit','-qm','base'])
        base=self.fixture.run_tool([git,'rev-parse','HEAD']).stdout.decode().strip()
        for p,text in zip(sources,final):p.write_text(text)
        self.fixture.run_tool([git,'add',*sources]);self.fixture.run_tool([git,'commit','-qm','head'])
        head=self.fixture.run_tool([git,'rev-parse','HEAD']).stdout.decode().strip()
        got=self.fixture.check(cfg,1,('--git-base',base,'--policy-commit',base,'--expect-tested-commit',head))
        rows={c['kind']:c for c in got['checks']}
        self.assertEqual((rows['branch_patch']['status'],rows['branch_patch']['actual']),('fail','50.00'))
        self.assertEqual((rows['function_patch']['status'],rows['function_patch']['actual']),('pass','100.00'))
        self.assertEqual(set(got['patch_files']),{'one/src/demo/Calc.java','two/src/demo/Calc.java'})

    def test_grouped_native_aggregate_only_partial_shards_and_native_union(self):
        shutil.copyfile(self.root/'grouped.xml',self.root/'first-grouped.xml')
        for name,arg in (('one','no'),('two','yes')):
            shutil.copyfile(self.root/(name+'.exec'),self.root/(name+'-first.exec'))
            self.fixture.run_tool([self.fixture.java,f'-javaagent:{self.fixture.agent}=destfile={name}.exec,append=false,sessionid={name}-second',
                                   '-cp',name+'/classes','demo.Calc',arg])
        self.fixture.run_tool([self.fixture.java,'-cp',self.fixture.cli+os.pathsep+'harness','GroupedExport'])
        self.assertEqual(self.counts('grouped.xml','BRANCH'),(2,4))
        cfg=self.fixture.config({'branches':{'project':{'min':'0'}},'functions':{'project':{'min':'66.66'}}},
                                flags_extra={'reports':['first-grouped.xml','grouped.xml']})
        got=self.fixture.check(cfg,1)
        rows={c['kind']:c for c in got['checks']}
        self.assertEqual(rows['branch_project']['status'],'inconclusive')
        self.assertEqual((rows['function_project']['status'],rows['function_project']['actual']),('pass','66.66'))
        # Native JaCoCo producer can merge the execution data first, establishing
        # the otherwise unidentifiable union of the two partial branch counts.
        path=self.root/'harness/GroupedExport.java'
        text=path.read_text().replace('loader.load(new File("two.exec"));','loader.load(new File("two.exec"));\n        loader.load(new File("one-first.exec"));\n        loader.load(new File("two-first.exec"));')
        path.write_text(text);self.fixture.javac('-cp',self.fixture.cli,'-d','harness','harness/GroupedExport.java')
        self.fixture.run_tool([self.fixture.java,'-cp',self.fixture.cli+os.pathsep+'harness','GroupedExport'])
        self.assertEqual(self.counts('grouped.xml','BRANCH'),(4,4))
        got=self.fixture.check(self.fixture.config({'branches':{'project':{'min':'100'}},'functions':{'project':{'min':'66.66'}}}),0)
        self.assertTrue(all(x['status']=='pass' for x in got['checks']))


class GcovNativeDeclaration(unittest.TestCase):
    def setUp(self):
        self.fixture=gcov_fixture.NativeGcovPolicy()
        self.addCleanup(self.fixture.doCleanups);self.fixture.setUp();self.root=self.fixture.root

    def test_native_gcov_cpp_multiline_header_without_body_attribution(self):
        git=shutil.which('git')
        if not git:
            self.skipTest('native Git unavailable')
        source='int unused(\n    int value = 2\n) {\n    return value + 1;\n}\nint main() { return 0; }\n'
        file=self.root/'main.cpp';file.write_text(source.replace('value = 2','value = 1'))
        env={**self.fixture.env,'GIT_AUTHOR_NAME':'Controlled fixture','GIT_COMMITTER_NAME':'Controlled fixture',
             'GIT_AUTHOR_EMAIL':'fixture@example.invalid','GIT_COMMITTER_EMAIL':'fixture@example.invalid'}
        def run(*args):
            p=subprocess.run(list(map(str,args)),cwd=self.root,env=env,capture_output=True,check=False,timeout=20)
            self.assertEqual(p.returncode,0,(args,p.stdout,p.stderr));return p.stdout
        run(git,'init','-q');run(git,'add','main.cpp');run(git,'commit','-qm','base')
        base=run(git,'rev-parse','HEAD').decode().strip()
        graph=self.fixture.compile('main.cpp',source);report=self.fixture.report(graph,'current')
        raw=json.loads(report.read_bytes())['files'][0]
        unused=next(f for f in raw['functions'] if f['demangled_name'].startswith('unused'))
        self.assertEqual((unused['start_line'],unused['execution_count']),(1,0))
        run(git,'add','main.cpp');run(git,'commit','-qm','head')
        got=self.fixture.check([report.name],{'functions':{'patch':{'min':'100'}}},1,args=('--git-base',base))
        self.assertEqual((got['checks'][0]['status'],got['checks'][0]['actual']),('fail','0.00'))
        # Fresh native report of a body-only edit is not a header change.
        base=run(git,'rev-parse','HEAD').decode().strip()
        graph=self.fixture.compile('main.cpp',source.replace('value + 1','value + 2'));report=self.fixture.report(graph,'body')
        run(git,'add','main.cpp');run(git,'commit','-qm','body')
        got=self.fixture.check([report.name],{'functions':{'patch':{'min':'100'}}},0,args=('--git-base',base))
        self.assertEqual(got['checks'][0]['status'],'not_applicable')
