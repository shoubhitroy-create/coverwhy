"""Adversarial CLI acceptance for unpublished v2 policy snapshots."""
import copy
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest

import coverwhy_policy as policy

CLI = Path(__file__).resolve().with_name('coverwhy_policy.py')
A, B = 'a'*40, 'b'*40


class SnapshotTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.cfg = self.root/'coverwhy.json'
        self.report = self.root/'unit.info'
        self.snapshot = self.root/'base.json'
        (self.root/'x.py').write_text('x=1\n', encoding='utf-8')
        self.report.write_text('SF:x.py\nDA:1,1\nend_of_record\n', encoding='utf-8')
        self.config = {'schema_version': 1, 'flags': {'unit': {'format': 'lcov', 'reports': ['unit.info'],
                       'carryforward': True, 'max_carried_runs': 1}}, 'project': {'min': '100'}}
        self.write_config()

    def write_config(self):
        self.cfg.write_text(json.dumps(self.config), encoding='utf-8')

    def run_cli(self, *args, code=None):
        result = subprocess.run([sys.executable, '-B', str(CLI), '--config', str(self.cfg), '--json', *map(str,args)],
                                cwd=self.root, text=True, capture_output=True, check=False, timeout=20)
        if code is not None:
            self.assertEqual(result.returncode, code, result.stdout+result.stderr)
        self.assertNotIn('Traceback', result.stderr)
        return json.loads(result.stdout) if result.stdout else result.stderr, result.returncode

    def save(self, *args, commit=A):
        self.run_cli('--commit',commit,'--save-snapshot',self.snapshot,*args,code=0)
        return json.loads(self.snapshot.read_text(encoding='utf-8'))

    def reject_mutation(self, source, mutate):
        other = self.root/'bad.json'
        payload = copy.deepcopy(source); mutate(payload)
        other.write_text(json.dumps(payload), encoding='utf-8')
        self.run_cli('--baseline',other,code=2)

    def test_v2_snapshot_roundtrip_and_threshold_change_remains_valid(self):
        data = self.save()
        self.assertEqual(data['schema_version'], policy.SNAPSHOT_SCHEMA_VERSION)
        self.assertEqual(data['config_digest'], policy._digest(data['config_identity']))
        self.assertEqual(data['config_identity']['flags']['unit']['expected_reports'],1)
        # Identity retains hashes, not path/pattern declarations from the config.
        self.assertNotIn('unit.info',json.dumps(data['config_identity']))
        self.config['project']['min']='99'; self.write_config()
        report,_=self.run_cli('--baseline',self.snapshot,code=0)
        self.assertEqual(report['baseline_commit'],A)
        self.assertEqual(report['scopes']['total']['covered'],1)

    def test_printable_report_basename_roundtrip(self):
        name = 'unit résumé.info'
        self.report.rename(self.root/name)
        self.config['flags']['unit']['reports'] = [name]
        self.write_config()
        data = self.save()
        self.assertTrue(data['complete'])
        self.assertEqual(data['flags']['unit']['reports'][0]['file'], name)
        report, _ = self.run_cli('--baseline', self.snapshot, code=0)
        self.assertEqual(report['verdict'], 'pass')
        self.assertEqual(report['flags']['unit']['reports'][0]['file'], name)

    @unittest.skipUnless(os.name == 'posix', 'POSIX filesystem permits control characters in filenames')
    def test_nonprintable_report_basename_refuses_unreadable_snapshot_only(self):
        # A valid report and path should still evaluate in the ordinary CLI.
        # Do not write metadata that the snapshot reader would reject.
        name = 'unit\nresults.info'
        self.report.rename(self.root/name)
        self.config['flags']['unit']['reports'] = [name]
        self.write_config()
        report, _ = self.run_cli(code=0)
        self.assertEqual(report['verdict'], 'pass')
        self.assertEqual(report['flags']['unit']['reports'][0]['file'], name)
        message, _ = self.run_cli('--advisory', '--commit', A, '--save-snapshot', self.snapshot, code=2)
        self.assertIn('cannot save snapshot', message)
        self.assertIn('rename the report', message)
        self.assertNotIn(name, message)
        self.assertFalse(self.snapshot.exists())
        # Fixing the filename and updating its report selection works.
        (self.root/name).rename(self.report)
        self.config['flags']['unit']['reports'] = [self.report.name]
        self.write_config()
        self.assertTrue(self.save()['complete'])
        self.run_cli('--baseline', self.snapshot, code=0)

    @unittest.skipUnless(os.name == 'posix', 'POSIX filesystem permits literal backslash in filenames')
    def test_printable_backslash_report_basename_roundtrip_on_posix(self):
        name = r'unit\results.info'
        self.report.rename(self.root/name)
        self.config['flags']['unit']['reports'] = [name]
        self.write_config()
        data = self.save()
        self.assertEqual(data['flags']['unit']['reports'][0]['file'], name)
        self.run_cli('--baseline', self.snapshot, code=0)

    def test_original_schema_and_invalid_snapshot_mutations_fail_closed(self):
        snapshot=self.save()
        def flag(d): return d['flags']['unit']
        def entry(d): return flag(d)['files']['x.py']
        edits=[
            lambda d:d.update(schema_version=1), lambda d:d.update(complete=1),
            lambda d:d.update(commit='truncated'), lambda d:d.update(config_digest='0'*64),
            lambda d:d['config_identity']['flags']['unit'].update(expected_reports=2),
            lambda d:d['flags'].update(unknown=copy.deepcopy(flag(d))),
            lambda d:flag(d).update(format='cobertura'),
            lambda d:entry(d).update(sha='not-a-digest'), lambda d:entry(d).update(measured='1'*64),
            lambda d:entry(d).update(cells=[[0,1]]),lambda d:entry(d).update(cells=[[1,2]]),
            lambda d:entry(d).update(cells=[[1,0],[1,1]]),
            lambda d:entry(d).update(cells=[[1,True]]),lambda d:entry(d).update(cells=[[1,1,99]]),
            lambda d:flag(d)['reports'][0].update(sha256='bad'),
            lambda d:flag(d)['reports'][0].update(bytes=-1),
            lambda d:flag(d)['reports'][0].update(bytes=True),
            lambda d:flag(d)['reports'].append(copy.deepcopy(flag(d)['reports'][0])),
            lambda d:flag(d).update(reports=[]),
            lambda d:flag(d)['files'].update({'../outside':copy.deepcopy(entry(d))}),
            lambda d:flag(d).update(carried={'from_commit':A,'runs':1,'changed_files':[]}),
        ]
        for edit in edits:
            with self.subTest(edit=edit): self.reject_mutation(snapshot,edit)
        # Duplicate object keys are rejected before any flag evidence is decoded.
        duplicate=self.root/'duplicate.json'
        raw=json.dumps(snapshot); marker='"flags": {"unit": '
        self.assertIn(marker,raw)
        duplicate.write_text(raw.replace(marker,'"flags": {"unit": {}, "unit": ',1),encoding='utf-8')
        message,_=self.run_cli('--baseline',duplicate,code=2)
        self.assertIn('snapshot',message)

    def test_changed_report_patterns_cardinality_and_source_root_block_comparison(self):
        original=self.save(); flag=self.config['flags']['unit']
        for change in ({'reports':['renamed-suite.info']}, {'expected_reports':2}):
            with self.subTest(change=change):
                before=copy.deepcopy(flag); flag.update(change); self.write_config()
                self.assertNotEqual(policy.load_config(self.cfg)['digest'],original['config_digest'])
                report,_=self.run_cli('--baseline',self.snapshot,code=1)
                self.assertTrue(any('different flags' in p['reason'] for p in report['problems']))
                flag.clear(); flag.update(before); self.write_config()
        alternate=self.root/'alt'; alternate.mkdir(); shutil.copy(self.root/'x.py',alternate/'x.py')
        report,_=self.run_cli('--root',alternate,'--baseline',self.snapshot,code=1)
        self.assertTrue(any('different flags' in p['reason'] for p in report['problems']))
        # Relocating the whole checkout preserves the effective config-relative root.
        new=self.root/'moved'; new.mkdir()
        for source in (self.cfg,self.report,self.snapshot,self.root/'x.py'):
            shutil.copy(source,new/source.name)
        self.cfg=new/self.cfg.name
        result,_=self.run_cli('--baseline',new/self.snapshot.name,code=0)
        self.assertEqual(result['baseline_commit'],A)

    def test_carry_origin_age_and_changed_file_structural_validation(self):
        fresh=self.save()
        carried=copy.deepcopy(fresh)
        carried['complete']=False; carried['commit']=B
        carried['flags']['unit']['carried']={'from_commit':A,'runs':1,'changed_files':[]}
        path=self.root/'carried.json'; path.write_text(json.dumps(carried),encoding='utf-8')
        # A structurally valid historical snapshot is still not a fresh baseline.
        self.assertFalse(policy.load_snapshot(path)['complete'])
        self.run_cli('--baseline',path,code=1)
        def c(d): return d['flags']['unit']['carried']
        def e(d): return d['flags']['unit']['files']['x.py']
        edits=[lambda d:c(d).update(runs=-10),lambda d:c(d).update(runs=0),
               lambda d:c(d).update(runs=True),lambda d:c(d).update(runs=policy.MAX_CARRIED_RUNS+1),
               lambda d:c(d).update(from_commit='not-a-commit'),lambda d:c(d).update(from_commit=None),
               lambda d:c(d).update(changed_files=['x.py','x.py']),
               lambda d:c(d).update(changed_files=['x.py']),lambda d:e(d).update(sha='a'*64),
               lambda d:(e(d).update(sha='a'*64),c(d).update(changed_files=['x.py'])),
               lambda d:d.update(complete=True)]
        for edit in edits:
            with self.subTest(edit=edit): self.reject_mutation(carried,edit)
        unbound=copy.deepcopy(fresh); unbound['commit']=None
        path.write_text(json.dumps(unbound),encoding='utf-8')
        data=policy.load_snapshot(path)
        cfg=policy.load_config(self.cfg)
        with self.assertRaisesRegex(policy.PolicyError,'carried origin commit'):
            policy.carry_forward('unit',cfg['flags']['unit'],data,policy.Source(self.root))

    def test_invalid_go_snapshot_blocks_fail_closed(self):
        self.config['flags']['unit'].update(format='go',reports=['unit.out']); self.write_config()
        (self.root/'x.go').write_text('package demo\nfunc a() {}\nfunc b() {}\n',encoding='utf-8')
        (self.root/'unit.out').write_text('mode: set\nx.go:2.1,2.9 1 1\nx.go:3.1,3.9 1 1\n',encoding='utf-8')
        data=self.save()
        def rows(d): return d['flags']['unit']['files']['x.go']['cells']
        for edit in (lambda d:rows(d)[0].__setitem__(0,0),
                     lambda d:rows(d)[0].__setitem__(2,1),
                     lambda d:rows(d)[0].__setitem__(4,2**63),
                     lambda d:rows(d)[0].__setitem__(5,2),
                     lambda d:rows(d).append(copy.deepcopy(rows(d)[0])),
                     lambda d:rows(d)[1].__setitem__(0,2)):
            with self.subTest(edit=edit): self.reject_mutation(data,edit)

    def test_explicit_cross_volume_root_preserves_hashed_identity(self):
        from unittest.mock import patch
        other=self.root/'another-volume'; other.mkdir()
        # Native Windows cross-drive relpath raises ValueError. Exercise the
        # portable path-identity branch without pretending a Windows runtime.
        with patch.object(policy.os.path,'relpath',side_effect=ValueError('different volumes')):
            one=policy._source_root_digest(other,self.root)
            two=policy._source_root_digest(other,self.root)
            distinct=policy._source_root_digest(self.root,other)
        self.assertEqual(one,two)
        self.assertNotEqual(one,distinct)
        self.assertEqual(len(one),64)
        self.assertNotIn(str(other),one)

    def test_bad_path_fixes_shapes_are_usage_errors(self):
        for value in (None,1,'not-a-list',{},False):
            self.config['path_fixes']=value; self.write_config()
            message,_=self.run_cli(code=2)
            self.assertIn('path_fixes',message)

    @unittest.skipUnless(shutil.which('git'),'Git unavailable')
    def test_actual_git_merge_base_and_head_bound_to_snapshots(self):
        def git(*args):
            return subprocess.run(['git','-c','user.name=t','-c','user.email=t@example.invalid','-c','commit.gpgsign=false',*args],
                                  cwd=self.root,check=True,capture_output=True,text=True).stdout.strip()
        (self.root/'.gitignore').write_text('*.json\n*.info\n',encoding='utf-8')
        git('init','-q'); git('add','.gitignore','x.py'); git('commit','-qm','base')
        first=git('rev-parse','HEAD'); self.assertNotEqual(first,A)
        data=self.save(commit=first)
        git('commit','--allow-empty','-qm','head'); head=git('rev-parse','HEAD')
        report,_=self.run_cli('--git-base',first,'--baseline',self.snapshot,'--commit',head,code=0)
        self.assertEqual(report['commit'],head); self.assertEqual(report['baseline_commit'],first)
        bad=self.root/'wrong-origin.json'; data['commit']=A; bad.write_text(json.dumps(data),encoding='utf-8')
        message,_=self.run_cli('--git-base',first,'--baseline',bad,code=2)
        self.assertIn('actual Git merge base',message)
        message,_=self.run_cli('--git-base',first,'--baseline',self.snapshot,'--commit',B,code=2)
        self.assertIn('actual Git HEAD',message)
        self.run_cli('--baseline',self.snapshot,'--expect-baseline-commit',A,code=2)
        self.run_cli('--git-base',first,'--commit','bogus',code=2)

if __name__ == '__main__':
    unittest.main()
