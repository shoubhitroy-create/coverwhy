"""Offline entry-point and adversarial history regression tests."""
import json
from pathlib import Path
import sqlite3
import subprocess
import sys
import tempfile
import unittest

import coverwhy_history as history

BASE = ['--project','demo','--branch','main','--scope','unit-linux']
SHA1 = 'a'*40
SHA2 = 'b'*40
T1 = '2026-01-01T00:00:00Z'
T2 = '2026-01-01T00:01:00Z'
T3 = '2026-01-01T00:02:00Z'
T4 = '2026-01-01T00:03:00Z'


class HistoryTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.db = self.root/'history.sqlite'
        self.c1 = self.write('old.info', 'TN:\nSF:private-token-GENERIC.py\nDA:1,1\nDA:2,0\nDA:3,0\nDA:4,0\nLF:4\nLH:1\nend_of_record\n')
        self.c2 = self.write('new.info', 'TN:\nSF:private-token-GENERIC.py\nDA:1,1\nDA:2,0\nLF:2\nLH:1\nend_of_record\n')
        self.t1 = self.write('a.xml','<testsuite name="s" tests="2" failures="0"><testcase name="PRIVATE-ID" classname="c"/><testcase name="b" classname="c"/></testsuite>')
        self.t2 = self.write('b.xml','<testsuite name="s" tests="2" failures="1"><testcase name="PRIVATE-ID" classname="c"><failure message="PRIVATE-ERROR"/></testcase><testcase name="b" classname="c"/></testsuite>')
        self.cli('init','--db',self.db)

    def write(self, name, content):
        path = self.root/name
        path.write_text(content, encoding='utf-8')
        return path

    def cli(self,*args,ok=True):
        result = subprocess.run([sys.executable,'-B','-m','coverwhy_history',*map(str,args)],capture_output=True,text=True,check=False)
        self.assertEqual(result.returncode,0 if ok else 2, result.stdout+result.stderr)
        if ok:
            return json.loads(result.stdout)
        return result.stderr

    def record(self, run, time, *args, base=BASE, commit=SHA1,ok=True):
        return self.cli('record','--db',self.db,*base,'--run-id',run,'--commit',commit,'--observed-at',time,*args,ok=ok)

    def trend(self,*args,base=BASE):
        return self.cli('trend','--db',self.db,*base,*args)

    def baseline(self,*args,base=BASE,ok=True):
        return self.cli('baseline','--db',self.db,*base,'--family','coverage','--format','lcov','--before',T4,*args,ok=ok)

    def flag_record(self, flag, run, time, *args, commit=SHA1, base=BASE, ok=True):
        return self.record(run,time,'--flag',flag,*args,commit=commit,base=base,ok=ok)

    def flag_reference(self, flag, run='old', time=T1, report=None, **kwargs):
        return self.flag_record(flag,run,time,'--coverage',report or self.c1,
                                '--complete','--ci-state','passed','--reference',**kwargs)

    def flag_omission(self, flag, run='now', time=T3, **kwargs):
        return self.flag_record(flag,run,time,'--no-reports','--omitted',commit=SHA2,**kwargs)

    def evidence(self, flags, *, run='now', commit=SHA2, time=T3, age=None, fmt='lcov', ok=True, base=BASE):
        extra = [item for flag in flags for item in ('--expected-flag', flag)]
        if age is not None:
            extra.extend(('--reference-max-age-seconds',str(age)))
        return self.cli('flag-evidence','--db',self.db,*base,'--run-id',run,'--commit',commit,
                        '--observed-at',time,'--format',fmt,*extra,ok=ok)

    def audit(self, *inventory, base=BASE, flag=None, ok=True):
        options = ['--flag',flag] if flag else []
        for run,commit,when in inventory:
            options += ['--expect',run,commit,when]
        return self.cli('audit-trend','--db',self.db,*base,*options,ok=ok)

    def test_audit_does_not_merge_conflicting_lcov_source_versions(self):
        # LCOV version IDs describe the file's source version, not an
        # authenticated CI commit. Two different nonempty IDs cannot prove
        # valid coverage from one checkout, even when the ledger matches.
        def shard(path, version, first, second):
            label = f"VER:{version}\n" if version is not None else ""
            return (f"SF:{path}\n{label}DA:1,{first}\nDA:2,{second}\nLF:2\nLH:1\nend_of_record\n")

        path = "/repo/a.py"
        old = shard(path, "old-version", 1, 0)
        new = shard(path, "new-version", 0, 1)
        base = self.write("version-baseline.info", old)
        self.record("r1", T1, "--coverage", base, "--tests", self.t1, "--complete")
        self.record("r2", T2, "--coverage", self.write("mixed.info", old + new),
                    "--tests", self.t2, "--complete", commit=SHA2)
        # Out-of-order expectations do not change chronological adjacency.
        report = self.audit(("r2", SHA2, T2), ("r1", SHA1, T1))
        self.assertEqual(report["inventory_status"], "matched")
        row = report["rows"][1]
        self.assertEqual(row["observation"]["coverage"]["state"], "incomplete")
        self.assertNotIn("percentage_display", row["observation"]["coverage"])
        self.assertEqual(row["deltas"]["coverage"], {"status": "no_comparable_observation"})
        self.assertEqual(row["deltas"]["tests"]["failure"], 1)
        # A conflicting observation must not become a marked reference.
        self.assertIn("reference requires", self.record("invalid", T3, "--coverage", self.root/"mixed.info",
                                                        "--reference", "--complete", "--ci-state", "passed", ok=False))

        controls = [
            (old + shard(path, "old-version", 0, 1), "observed"),
            (old + shard(path, None, 0, 1), "observed"),
            (old + shard(path, "", 0, 1), "observed"),
            (old + shard("/other/a.py", "different-version", 0, 1), "observed"),
            (shard("C:\\repo\\a.py", "v1", 1, 0) +
             shard("C:/repo/a.py", "v2", 0, 1), "incomplete"),
            (shard("C:\\repo\\a.py", "v1", 1, 0) +
             shard("C:/repo/a.py", "v1", 0, 1), "observed"),
        ]
        for i, (text, state) in enumerate(controls):
            with self.subTest(state=state, index=i):
                result = self.record(f"case-{i}", T3, "--coverage", self.write(f"control-{i}.info", text), "--complete")
                self.assertEqual(result["observation"]["coverage"]["state"], state)
                if state == "observed":
                    self.assertIn("percentage_display", result["observation"]["coverage"])

        # Stable parser output is not changed by the history-specific opt-in.
        original = history.coverwhy.read_profile(self.root/"mixed.info")
        self.assertEqual(original.files[path], (2, 2))
        self.assertFalse(original.notes)

    def test_audit_unrecorded_run_is_not_a_delta_or_zero(self):
        self.record('r1',T1,'--coverage',self.c1,'--complete')
        self.record('r3',T3,'--coverage',self.c2,'--complete')
        self.assertEqual(self.trend()['rows'][1]['deltas']['coverage']['percentage_points_display'],'25.000000')
        before = self.db.read_bytes()
        report = self.audit(('r1',SHA1,T1),('r2',SHA1,T2),('r3',SHA1,T3))
        self.assertEqual(report['schema'],'coverwhy-history-inventory-trend-v1')
        self.assertEqual(report['inventory_status'],'discrepancies')
        self.assertEqual([r['identity_status'] for r in report['rows']],['matched','missing','matched'])
        self.assertIsNone(report['rows'][1]['observation'])
        self.assertTrue(all(row['deltas']['coverage']=={'status':'missing_expected_run'} for row in report['rows'][1:]))
        self.assertEqual(self.db.read_bytes(),before)

    def test_audit_provenance_mismatch_blocks_both_neighbors(self):
        for r,t in [('r1',T1),('r2',T2),('r3',T3)]:
            self.record(r,t,'--coverage',self.c1,'--complete')
        for expected in [(SHA2,T2),(SHA1,'2026-01-01T00:01:59Z')]:
            with self.subTest(expected=expected):
                report = self.audit(('r1',SHA1,T1),('r2',*expected),('r3',SHA1,T3))
                self.assertEqual(report['inventory_status'],'discrepancies')
                self.assertEqual(report['rows'][1]['identity_status'],'mismatch')
                self.assertIsNone(report['rows'][1]['observation'])
                self.assertTrue(all(r['deltas']['coverage']=={'status':'run_identity_mismatch'} for r in report['rows'][1:]))
        # Same ID exists in the series, but recorded outside the requested window.
        single = self.audit(('r1',SHA1,T3))
        self.assertEqual(single['rows'][0]['identity_status'],'mismatch')

    def test_audit_unlisted_sibling_or_intervening_run_breaks_only_affected_edges(self):
        for r,t in [('r1',T1),('extra',T2),('r3',T3),('r4',T4)]:
            self.record(r,t,'--coverage',self.c1,'--complete')
        expectations = [('r1',SHA1,T1),('r3',SHA1,T3),('r4',SHA1,T4)]
        report = self.audit(*expectations)
        self.assertEqual([r['run_id'] for r in report['unmatched_in_window']],['extra'])
        self.assertEqual(report['rows'][1]['deltas']['coverage'],{'status':'unlisted_or_mismatched_observation'})
        self.assertEqual(report['rows'][2]['deltas']['coverage']['status'],'observed_delta')
        self.record('sibling',T3,'--coverage',self.c2,'--complete')
        tied = self.audit(*expectations)
        self.assertEqual(tied['rows'][2]['deltas']['coverage'],{'status':'ambiguous_time'})

    def test_audit_respects_series_formats_and_metric_completeness(self):
        self.cli('migrate','--db',self.db)
        self.flag_reference('unit','r1',T1)
        self.flag_omission('unit','r2',T2)
        self.record('r2',T2,'--tests',self.t1,'--complete',base=['--project','demo','--branch','dev','--scope','unit-linux'])
        self.record('r1',T1,'--coverage',self.c1,'--tests',self.t1,'--complete')
        self.record('r2',T2,'--coverage',self.c2,'--tests',self.t2,'--complete',commit=SHA2)
        series = [('r2',SHA2,T2),('r1',SHA1,T1)]
        normal = self.audit(*series)
        self.assertEqual(normal['inventory_status'],'matched')
        self.assertEqual(normal['rows'][1]['deltas']['coverage']['percentage_points_display'],'25.000000')
        self.assertEqual(normal['rows'][1]['deltas']['tests']['failure'],1)
        omitted = self.audit(*series,flag='unit')
        self.assertEqual(omitted['inventory_status'],'matched')
        self.assertEqual(omitted['rows'][1]['deltas']['coverage'],{'status':'no_comparable_observation'})
        self.assertEqual(self.audit(*series,flag='other')['rows'][0]['identity_status'],'missing')
        self.assertEqual(self.audit(('r1',SHA1,T1),base=['--project','demo','--branch','dev','--scope','unit-linux'])['rows'][0]['identity_status'],'missing')

    def test_audit_rejects_duplicate_ids_suppresses_expected_ties_and_caps_actuals(self):
        self.record('r1',T1,'--coverage',self.c1,'--complete')
        self.record('r2',T2,'--coverage',self.c2,'--complete')
        self.assertIn('distinct',self.audit(('r1',SHA1,T1),('r1',SHA2,T2),ok=False))
        self.assertIn('commit',self.audit(('r1','short',T1),ok=False))
        self.assertIn('timestamp',self.audit(('r1',SHA1,'bad-time'),ok=False))
        self.record('tie',T1,'--no-reports')
        result = self.audit(('r1',SHA1,T1),('tie',SHA1,T1),('r2',SHA1,T2))
        self.assertTrue(all(r['deltas']['tests']=={'status':'ambiguous_time'} for r in result['rows']))
        # Create many genuine-schema explicit gap entries without 1000 subprocesses.
        with sqlite3.connect(self.db) as db:
            gap = db.execute("SELECT * FROM runs WHERE run_id='tie'").fetchone()
            db.executemany("INSERT INTO runs VALUES (?,?,?,?,?,?,?,?,?,?,?)",
                           [(*gap[:3],f'gap-{i}',*gap[4:]) for i in range(history.MAX_ROWS)])
        capped = self.audit(('r1',SHA1,T1),('r2',SHA1,T2))
        self.assertEqual(capped['inventory_status'],'window_over_limit')
        self.assertEqual(capped['rows'],[])

    def test_migration_explicit_and_legacy_unchanged(self):
        self.record('old',T1,'--coverage',self.c1,'--reference','--complete','--ci-state','passed')
        old_trend, old_ref = self.trend(), self.baseline()
        before = self.db.read_bytes()
        self.assertIn('explicit migrate',self.flag_reference('unit',ok=False))
        self.assertIn('explicit migrate',self.cli('trend','--db',self.db,*BASE,'--flag','unit',ok=False))
        self.assertIn('explicit migrate',self.evidence(['unit'],ok=False))
        self.assertEqual(self.db.read_bytes(),before)
        self.assertEqual(self.cli('migrate','--db',self.db),{'schema':history.FLAG_SCHEMA,'status':'migrated'})
        after = self.db.read_bytes()
        self.assertEqual(self.cli('migrate','--db',self.db)['status'],'unchanged')
        self.assertEqual(self.db.read_bytes(),after)
        self.assertEqual(self.trend(),old_trend)
        self.assertEqual(self.baseline(),old_ref)
        self.assertEqual(self.evidence(['unit'])['flags'][0]['reason'],'current_flag_missing')
        # Same run ID and scope may be recorded independently for two flags.
        self.flag_reference('unit')
        self.flag_reference('integration',report=self.c2)
        self.assertEqual(self.trend(),old_trend)
        unit = self.trend('--flag','unit')
        integ = self.trend('--flag','integration')
        self.assertEqual(unit['schema'],history.FLAG_SCHEMA)
        self.assertEqual(unit['rows'][0]['coverage']['measured'],4)
        self.assertEqual(integ['rows'][0]['coverage']['measured'],2)
        self.assertEqual(unit['rows'][0]['flag'],'unit')
        self.assertFalse(unit['rows'][0]['omitted'])
        self.assertEqual(self.baseline('--flag','unit')['observation']['flag'],'unit')
        self.assertIn('conflicting repeated run identity',self.flag_reference('unit',report=self.c2,ok=False))
        self.assertEqual(self.flag_reference('unit')['status'],'unchanged')
        # Legacy record after migration still uses schema v1 and legacy namespace.
        self.assertEqual(self.record('legacy-after',T3,'--coverage',self.c2)['schema'],history.SCHEMA)
        self.assertEqual(len(self.trend()['rows']),2)
        self.assertEqual(len(self.trend('--flag','unit')['rows']),1)

    def test_fresh_flag_init_and_transactional_migration_rollback(self):
        from unittest.mock import patch
        self.record('prior',T1,'--coverage',self.c1)
        before = self.trend()
        def fail_after_table(db):
            db.execute(history.CREATE_FLAGS)
            raise sqlite3.OperationalError('synthetic migration interruption')
        with patch.object(history,'_add_flag_schema',side_effect=fail_after_table):
            with self.assertRaisesRegex(history.HistoryError,'rolled back'):
                history.migrate(self.db)
        with sqlite3.connect(self.db) as conn:
            self.assertEqual(conn.execute('PRAGMA user_version').fetchone()[0],history.VERSION)
            self.assertEqual(conn.execute("SELECT count(*) FROM sqlite_master WHERE name='flag_runs'").fetchone()[0],0)
        self.assertEqual(self.trend(),before)
        self.assertFalse(Path(str(self.db)+history._LOCK_SUFFIX).exists())
        self.assertFalse(Path(str(self.db)+'-journal').exists())
        fresh = self.root/'fresh.sqlite'
        self.assertEqual(self.cli('init','--db',fresh,'--flags')['schema'],history.FLAG_SCHEMA)
        self.db = fresh
        self.flag_reference('unit')
        self.assertEqual(self.trend('--flag','unit')['rows'][0]['run_id'],'old')
        self.assertEqual(self.trend()['rows'],[])

    def test_actual_vs_explicit_omission_separate_origin_never_aggregated(self):
        self.cli('migrate','--db',self.db)
        self.flag_reference('integration')
        self.flag_omission('integration')
        self.flag_record('unit','now',T3,'--coverage',self.c2,'--complete','--ci-state','passed',commit=SHA2)
        self.flag_record('failed','now',T3,'--no-reports','--ci-state','failed',commit=SHA2)
        self.flag_reference('failed')
        self.flag_reference('missing')
        malformed_tests = self.write('incomplete.xml','<testsuite tests="2"><testcase name="a" classname="c"/></testsuite>')
        self.flag_record('incomplete-tests','now',T3,'--coverage',self.c2,'--tests',malformed_tests,'--complete','--ci-state','passed',commit=SHA2)
        before = self.db.read_bytes()
        selected = ['unit','integration','failed','missing','incomplete-tests']
        ordinary = self.evidence(selected)
        flags = {row['flag']:row for row in ordinary['flags']}
        self.assertEqual(flags['unit']['status'],'actual')
        self.assertEqual(flags['unit']['current']['commit_sha'],SHA2)
        self.assertEqual(flags['unit']['current']['coverage']['measured'],2)
        self.assertEqual(flags['integration']['status'],'omitted')
        self.assertIsNone(flags['integration']['historical_reference'])
        optin = self.evidence(selected,age=120)
        flags = {row['flag']:row for row in optin['flags']}
        omitted = flags['integration']
        self.assertEqual(omitted['status'],'historical_reference_only')
        self.assertIsNone(omitted['current'])
        self.assertEqual(omitted['historical_reference']['commit_sha'],SHA1)
        self.assertEqual(omitted['historical_reference']['run_id'],'old')
        self.assertEqual(omitted['historical_reference']['observed_at'],T1)
        self.assertEqual(omitted['historical_reference']['age_seconds'],120)
        self.assertEqual(omitted['historical_reference']['coverage']['measured'],4)
        self.assertIsNone(optin['aggregate_current_coverage'])
        for flag in ('failed','missing','incomplete-tests'):
            self.assertEqual(flags[flag]['status'],'unknown')
            self.assertIsNone(flags[flag]['current'])
            self.assertIsNone(flags[flag]['historical_reference'])
        self.assertEqual(self.evidence(['integration'],age=119)['flags'][0]['reason'],'prior_reference_outside_age_bound')
        self.assertEqual(self.evidence(['integration'],age=120,fmt='go')['flags'][0]['reason'],'immediately_prior_flag_not_eligible')
        self.assertEqual(self.db.read_bytes(),before) # queries did not materialize carried rows
        rows = self.trend('--flag','integration')['rows']
        self.assertEqual(rows[1]['coverage']['state'],'not_collected')
        self.assertTrue(rows[1]['omitted'])
        self.assertEqual(rows[1]['deltas']['coverage']['status'],'no_comparable_observation')

    def test_reference_historical_cannot_bridge_intervening_unknown_or_ambiguous(self):
        self.cli('migrate','--db',self.db)
        bad = self.write('bad.info','TN:\nSF:x.py\nDA:1,1\nLF:1\nLH:0\nend_of_record\n')
        for flag, extra in [('failed',('--no-reports','--ci-state','failed')),
                            ('unknown-gap',('--no-reports',)),
                            ('omitted-gap',('--no-reports','--omitted')),
                            ('damaged',('--coverage',bad,'--complete','--ci-state','passed')),
                            ('unmarked',('--coverage',self.c2,'--complete','--ci-state','passed'))]:
            self.flag_reference(flag)
            self.flag_record(flag,'middle',T2,*extra)
            self.flag_omission(flag)
            row = self.evidence([flag],age=120)['flags'][0]
            self.assertEqual(row['reason'],'immediately_prior_flag_not_eligible')
            self.assertIsNone(row['historical_reference'])
        self.flag_reference('ambiguous','a',T2)
        self.flag_reference('ambiguous','b',T2)
        self.flag_omission('ambiguous')
        self.assertEqual(self.evidence(['ambiguous'],age=120)['flags'][0]['reason'],'ambiguous_prior_flag_observation')
        self.flag_reference('same-second','a',T3)
        self.flag_omission('same-second')
        self.assertEqual(self.evidence(['same-second'],age=120)['flags'][0]['reason'],'ambiguous_prior_flag_observation')

    def test_named_flag_different_scope_branch_run_and_unsafe_claim_do_not_match(self):
        self.cli('migrate','--db',self.db)
        self.flag_reference('old-name')
        self.flag_omission('new-name')
        self.flag_reference('renamed-module',base=['--project','demo','--branch','main','--scope','old-workload'])
        self.flag_omission('renamed-module')
        self.flag_reference('different-branch',base=['--project','demo','--branch','other','--scope','unit-linux'])
        self.flag_omission('different-branch')
        for flag in ('new-name','renamed-module','different-branch'):
            row=self.evidence([flag],age=120)['flags'][0]
            self.assertEqual(row['reason'],'no_prior_flag_observation')
            self.assertIsNone(row['historical_reference'])
        self.flag_reference('unit')
        self.flag_omission('unit')
        self.assertEqual(self.evidence(['unit'],age=120,commit=SHA1)['flags'][0]['reason'],'current_run_identity_mismatch')
        self.assertEqual(self.evidence(['unit'],age=120,time=T4)['flags'][0]['reason'],'current_run_identity_mismatch')
        self.assertEqual(self.evidence(['unit'],age=120,run='wrong-run')['flags'][0]['reason'],'current_flag_missing')
        for flags in (['unit','unit'],['x'+str(i) for i in range(33)],['bad name']):
            self.evidence(flags,age=120,ok=False)
        for invalid_age in (0,-1,history.MAX_REFERENCE_AGE_SECONDS+1):
            self.assertIn('reference age bound',self.evidence(['unit'],age=invalid_age,ok=False))
        self.flag_record('evil','x',T1,'--coverage',self.c1,'--omitted',ok=False)
        self.flag_record('evil','x',T1,'--no-reports','--omitted','--ci-state','passed',ok=False)
        self.flag_record('evil','x',T1,'--no-reports','--omitted','--ci-state','failed',ok=False)
        self.record('evil',T1,'--no-reports','--omitted',ok=False)
        self.assertEqual(self.trend('--flag','evil')['rows'],[])

    def test_migration_and_named_queries_preserve_sidecars_and_refuse_bad_schema(self):
        old = self.db.read_bytes()
        sidecar = Path(str(self.db)+'-journal')
        sidecar.write_bytes(b'sentinel')
        self.assertIn('sidecar',self.cli('migrate','--db',self.db,ok=False))
        self.assertEqual(sidecar.read_bytes(),b'sentinel')
        self.assertEqual(self.db.read_bytes(),old)
        sidecar.unlink()
        self.cli('migrate','--db',self.db)
        self.flag_omission('unit')
        with sqlite3.connect(self.db) as conn:
            conn.execute("UPDATE flag_runs SET ci_state='passed' WHERE flag='unit'")
        self.assertIn('invalid stored intentional omission',self.evidence(['unit'],ok=False))
        with sqlite3.connect(self.db) as conn:
            conn.execute('DROP INDEX flag_timeline')
        self.assertIn('unrecognized history database schema',self.cli('migrate','--db',self.db,ok=False))
        self.evidence(['unit'],ok=False)

    def test_exact_go_half_ties_rounded_once_in_both_directions(self):
        # These are valid, tiny saved Go-format profiles using weighted
        # statements; a 50-digit Decimal subtraction rounded the exact
        # -0.0096075pp tie toward zero and the dashboard refused that export.
        pairs = (
            (1,7680,8,234375,'-0.009608','down'),
            (8,234375,1,7680,'0.009608','up'),
            # Exact half to even zero, but direction is still mathematical.
            (59999998,600000000,60000001,600000000,'0.000000','up'),
            (60000001,600000000,59999998,600000000,'0.000000','down'),
            (1,2,2,3,'16.666667','up'),
            (2,3,1,2,'-16.666667','down'),
            (1,2,2,4,'0.000000','unchanged'),
        )
        for i,(ac,am,bc,bm,expected,direction) in enumerate(pairs):
            with self.subTest(pair=i):
                def report(name,covered,measured):
                    return self.write(name, 'mode: set\nx.go:1.1,1.3 '+str(covered)+' 1\n'
                                      'x.go:2.1,2.3 '+str(measured-covered)+' 0\n')
                ctx=['--project','test-rounding','--branch','main','--scope','go-'+str(i)]
                self.record('base',T1,'--coverage',report('base.out',ac,am),'--format','go','--complete',base=ctx)
                self.record('head',T2,'--coverage',report('head.out',bc,bm),'--format','go','--complete',base=ctx)
                rows=self.trend(base=ctx)['rows']
                self.assertEqual([(r['coverage']['covered'],r['coverage']['measured']) for r in rows],[(ac,am),(bc,bm)])
                delta=rows[1]['deltas']['coverage']
                self.assertEqual(delta['status'],'observed_delta')
                self.assertEqual(delta['percentage_points_display'],expected)
                self.assertEqual(delta['coverage_fraction_direction'],direction)
                self.assertEqual(delta['covered'],bc-ac)
                self.assertEqual(delta['measured'],bm-am)

    def test_durable_trend_and_exact_percentage(self):
        a = self.record('a',T1,'--coverage',self.c1,'--tests',self.t1,'--complete','--ci-state','passed','--reference')
        self.record('b',T2,'--coverage',self.c2,'--tests',self.t2,'--complete','--ci-state','failed',commit=SHA2)
        self.assertEqual(a['observation']['coverage']['percentage_display'],'25.000000')
        rows = self.trend()['rows']
        self.assertEqual(rows[1]['coverage']['percentage_display'],'50.000000')
        self.assertEqual(rows[1]['deltas']['coverage'], {'status':'observed_delta','covered':0,'measured':-2,'files':0,'percentage_points_display':'25.000000','coverage_fraction_direction':'up','denominator_shrank':True,'file_count_changed':False})
        self.assertEqual(rows[1]['deltas']['tests']['failure'],1)
        self.assertEqual(rows[1]['ci_state'],'failed')
        self.assertEqual(self.baseline()['observation']['run_id'],'a')
        self.assertEqual(self.baseline('--commit',SHA2)['status'],'no_reference')
        for secret in ('private-token-GENERIC','PRIVATE-ID','PRIVATE-ERROR',str(self.root)):
            self.assertNotIn(secret,json.dumps(rows))
            self.assertNotIn(secret.encode(),self.db.read_bytes())

    def test_idempotent_same_aggregate_conflicting_run_rejected(self):
        self.record('a',T1,'--coverage',self.c1)
        self.assertEqual(self.record('a',T1,'--coverage',self.c1)['status'],'unchanged')
        self.assertIn('conflicting repeated run identity', self.record('a',T1,'--coverage',self.c2,ok=False))
        self.assertEqual(len(self.trend()['rows']),1)

    def test_incomplete_and_explicit_gap_never_interpolated(self):
        bad = self.write('incomplete.info','TN:\nSF:x.py\nDA:1,1\nLF:2\nLH:1\nend_of_record\n')
        mismatch = self.write('mismatch.xml','<testsuite tests="2"><testcase name="a" classname="c"/></testsuite>')
        self.record('a',T1,'--coverage',self.c1,'--complete')
        self.record('gap',T2,'--no-reports','--ci-state','failed')
        self.record('c',T3,'--coverage',bad,'--tests',mismatch,'--complete')
        self.record('d',T4,'--coverage',self.c2,'--complete')
        rows = self.trend()['rows']
        self.assertEqual(rows[1]['coverage']['state'],'not_collected')
        self.assertEqual(rows[2]['coverage']['state'],'incomplete')
        self.assertEqual(rows[2]['tests']['state'],'incomplete')
        for row in rows[1:]:
            self.assertEqual(row['deltas']['coverage']['status'],'no_comparable_observation')
        self.assertIn('explicit unattested gap',self.record('e','2026-01-01T00:04:00Z','--no-reports','--complete',ok=False))

    def test_parser_notes_do_not_promote_cobertura_or_lcov(self):
        import coverwhy
        def xml(lines):
            return ('<coverage lines-valid="2" lines-covered="1" line-rate=".5">'
                    '<packages><package name="p"><classes><class name="p" filename="PRIVATE.py">'
                    '<lines>'+lines+'</lines></class></classes></package></packages></coverage>')
        cbase = self.write('base.xml',xml('<line number="1" hits="1"/><line number="2" hits="0"/>'))
        damaged = self.write('damaged.xml',xml('<line number="1" hits="1"/>'))
        lcov_warn = self.write('warning.info','TN:\nSF:PRIVATE.py\nDA:1,1\nLF:1\nLH:0\nend_of_record\n')
        for fmt,base,head in [('cobertura',cbase,damaged),('lcov',self.c1,lcov_warn)]:
            with self.subTest(fmt=fmt):
                parsed = coverwhy.read_profile(head,fmt)
                self.assertTrue(parsed.notes)
                self.assertFalse(parsed.incomplete)  # Warning-only producer evidence was previously lost.
                key=['--project','demo','--branch','main','--scope',fmt]
                self.record('base',T1,'--coverage',base,'--format',fmt,'--complete','--ci-state','passed','--reference',base=key)
                self.assertIn('reference requires',self.record('head',T2,'--coverage',head,'--format',fmt,'--complete','--ci-state','passed','--reference',base=key,ok=False))
                accepted=self.record('head',T2,'--coverage',head,'--format',fmt,'--complete','--ci-state','passed',base=key)
                obs=accepted['observation']['coverage']
                self.assertEqual(obs['state'],'incomplete')
                self.assertEqual((obs['covered'],obs['measured']),(1,1))
                self.assertNotIn('percentage_display',obs)
                row=self.trend(base=key)['rows'][1]
                self.assertEqual(row['deltas']['coverage']['status'],'no_comparable_observation')
                ref=self.cli('baseline','--db',self.db,*key,'--family','coverage','--format',fmt,'--before',T3)
                self.assertEqual(ref['observation']['run_id'],'base')
                self.assertNotIn('PRIVATE.py',json.dumps(row))
        self.assertNotIn(b'PRIVATE.py',self.db.read_bytes())

    def test_init_reserved_sidecar_preserves_unrelated_file(self):
        for suffix in ('-journal','-wal','-shm'):
            fresh=self.root/('new'+suffix[1:]+'.sqlite')
            side=Path(str(fresh)+suffix)
            side.write_bytes(b'independent sentinel')
            self.assertIn('reserved database sidecar',self.cli('init','--db',fresh,ok=False))
            self.assertEqual(side.read_bytes(),b'independent sentinel')
            self.assertFalse(fresh.exists())
            self.assertFalse(Path(str(fresh)+history._LOCK_SUFFIX).exists())

    def test_record_and_queries_preserve_reserved_files(self):
        before=self.db.read_bytes()
        for suffix in ('-journal','-wal','-shm'):
            side=Path(str(self.db)+suffix)
            payload=self.c1.read_bytes()
            side.write_bytes(payload)
            self.assertIn('reserved database namespace',self.record('a',T1,'--coverage',side,ok=False))
            self.assertIn('reserved database sidecar',self.record('a',T1,'--coverage',self.c1,ok=False))
            self.assertIn('reserved database sidecar',self.cli('trend','--db',self.db,*BASE,ok=False))
            self.assertEqual(side.read_bytes(),payload)
            self.assertEqual(self.db.read_bytes(),before)
            self.assertFalse(Path(str(self.db)+history._LOCK_SUFFIX).exists())
            side.unlink()
        self.assertEqual(self.trend()['rows'],[])

    def test_lock_report_and_reserved_hardlink_alias_preserved(self):
        import os
        lease=Path(str(self.db)+history._LOCK_SUFFIX)
        payload=self.c1.read_bytes()
        lease.write_bytes(payload)
        self.assertIn('reserved database namespace',self.record('a',T1,'--coverage',lease,ok=False))
        self.assertEqual(lease.read_bytes(),payload)
        alias=self.root/'lock-report.info'
        os.link(lease,alias)
        self.assertIn('unsafe database lease path',self.record('a',T1,'--coverage',alias,ok=False))
        self.assertEqual(lease.read_bytes(),payload)
        self.assertEqual(alias.read_bytes(),payload)
        alias.unlink(); lease.unlink()
        journal=Path(str(self.db)+'-journal')
        os.link(self.c1,journal)
        self.assertIn('reserved database sidecar',self.record('a',T1,'--coverage',self.c1,ok=False))
        self.assertEqual(journal.read_bytes(),payload)
        self.assertEqual(self.c1.read_bytes(),payload)
        journal.unlink()
        self.assertEqual(self.trend()['rows'],[])

    @unittest.skipIf(sys.platform.startswith('win'),'symlink creation may require Windows privilege')
    def test_dangling_sidecar_and_lease_ownership(self):
        side=Path(str(self.db)+'-wal')
        target=self.root/'does-not-exist'
        side.symlink_to(target)
        self.assertIn('reserved database sidecar',self.record('a',T1,'--coverage',self.c1,ok=False))
        self.assertTrue(side.is_symlink()); self.assertEqual(side.readlink(),target); side.unlink()
        lease=Path(str(self.db)+history._LOCK_SUFFIX)
        lease.symlink_to(target)
        self.assertIn('unsafe database lease path',self.record('a',T1,'--coverage',self.c1,ok=False))
        self.assertTrue(lease.is_symlink()); self.assertEqual(lease.readlink(),target); lease.unlink()
        original=self.root/'held-lease'
        with self.assertRaisesRegex(history.HistoryError,'lease identity changed'):
            with history._db_lease(self.db):
                lease.rename(original)
                lease.write_bytes(b'replacement is not ours')
        self.assertEqual(lease.read_bytes(),b'replacement is not ours')
        self.assertTrue(original.is_file())
        lease.unlink(); original.unlink()

    def test_unexpected_wal_mode_rejected_without_sidecar_creation(self):
        conn=sqlite3.connect(self.db)
        self.assertEqual(conn.execute('PRAGMA journal_mode=WAL').fetchone()[0],'wal')
        conn.close()
        before=self.db.read_bytes()
        self.assertEqual(before[18:20],b'\x02\x02')
        for suffix in history._SIDECAR_SUFFIXES:
            self.assertFalse(Path(str(self.db)+suffix).exists())
        self.assertIn('rollback-journal',self.cli('trend','--db',self.db,*BASE,ok=False))
        self.assertIn('rollback-journal',self.record('a',T1,'--coverage',self.c1,ok=False))
        self.assertEqual(self.db.read_bytes(),before)
        for suffix in (*history._SIDECAR_SUFFIXES,history._LOCK_SUFFIX):
            self.assertFalse(Path(str(self.db)+suffix).exists())

    def test_stale_lease_not_automatically_unlinked(self):
        import contextlib,io
        from unittest import mock
        lease=Path(str(self.db)+history._LOCK_SUFFIX)
        lease.write_bytes(b'unrelated lock sentinel')
        with mock.patch.object(history,'_LOCK_WAIT_SECONDS',0), contextlib.redirect_stderr(io.StringIO()) as stderr:
            result=history.main(['trend','--db',str(self.db),*BASE])
            self.assertEqual(result,2)
            self.assertIn('database lease busy or stale',stderr.getvalue())
        self.assertEqual(lease.read_bytes(),b'unrelated lock sentinel')
        lease.unlink()
        self.assertEqual(self.trend()['rows'],[])

    def test_cross_format_scope_branch_and_unattested(self):
        go = self.write('go.out','mode: set\np.go:1.1,1.5 1 1\n')
        self.record('a',T1,'--coverage',self.c1,'--complete')
        self.record('b',T2,'--coverage',go,'--complete')
        self.record('c',T3,'--coverage',go)
        self.assertEqual(self.trend()['rows'][1]['deltas']['coverage']['status'],'incompatible_coverage_format')
        self.assertEqual(self.trend()['rows'][2]['deltas']['coverage']['status'],'completeness_not_attested')
        for branch,scope in [('other','unit-linux'),('main','different')]:
            key = ['--project','demo','--branch',branch,'--scope',scope]
            self.record('a',T1,'--coverage',self.c2,base=key)
            self.assertEqual(len(self.trend(base=key)['rows']),1)
            self.assertEqual(self.baseline(base=key)['status'],'no_reference')
        self.assertEqual(len(self.trend()['rows']),3)

    def test_simultaneous_timestamps_no_inferred_order(self):
        self.record('a',T1,'--coverage',self.c1,'--complete')
        for run in ('z','b'):
            self.record(run,T2,'--coverage',self.c2,'--complete','--ci-state','passed','--reference')
        self.record('d',T3,'--coverage',self.c2,'--complete')
        rows = self.trend()['rows']
        self.assertEqual([r['run_id'] for r in rows], ['a','b','z','d'])
        self.assertTrue(all(r['deltas']['coverage']['status']=='ambiguous_time' for r in rows[1:]))
        self.assertEqual(self.baseline()['status'],'ambiguous_reference')
        limited = self.trend('--limit','2')
        self.assertTrue(limited['truncated'])
        self.assertEqual(limited['rows'][1]['deltas']['coverage']['status'],'ambiguous_time')

    def test_reference_requires_explicit_good_and_complete(self):
        for extra in [[],['--complete'],['--ci-state','passed'],['--complete','--ci-state','failed']]:
            self.assertIn('reference requires',self.record('a',T1,'--coverage',self.c1,'--reference',*extra,ok=False))
        self.record('a',T1,'--coverage',self.c1,'--complete','--ci-state','passed')
        self.assertEqual(self.baseline()['status'],'no_reference')
        nofmt = self.cli('baseline','--db',self.db,*BASE,'--before',T4,'--family','coverage',ok=False)
        self.assertIn('requires exact report format',nofmt)

    def test_invalid_inputs_nonmutating_and_no_raw_error_leak(self):
        before = self.db.read_bytes()
        for commit,time in [('fake',T1),(SHA1,'2026-02-30T00:00:00Z'),(SHA1,'2026-01-01T00:00:00+00:00')]:
            self.record('x',time,'--coverage',self.c1,commit=commit,ok=False)
        malformed = self.write('PRIVATE.xml','<testsuite name="SECRET"><broken')
        err = self.record('a',T1,'--coverage',self.c1,'--tests',malformed,ok=False)
        self.assertNotIn('PRIVATE',err); self.assertNotIn('SECRET',err)
        self.record('b',T2,'--coverage',self.db,ok=False)
        self.record('c',T3,ok=False)
        self.record('d',T4,'--no-reports','--format','lcov',ok=False)
        self.assertEqual(self.db.read_bytes(),before)
        self.assertEqual(self.trend()['rows'],[])

    def test_foreign_db_and_schema_tampering(self):
        foreign = self.root/'foreign.sqlite'
        with sqlite3.connect(foreign) as conn:
            conn.execute('CREATE TABLE own(value TEXT)')
        before = foreign.read_bytes()
        self.cli('init','--db',foreign,ok=False)
        self.cli('record','--db',foreign,*BASE,'--run-id','a','--commit',SHA1,'--observed-at',T1,'--coverage',self.c1,ok=False)
        self.assertEqual(foreign.read_bytes(),before)
        with sqlite3.connect(self.db) as conn:
            conn.execute('CREATE TABLE unwanted(value TEXT)')
        self.cli('trend','--db',self.db,*BASE,ok=False)

    def test_tampered_hidden_name_trigger_and_nested_json(self):
        self.record('a',T1,'--coverage',self.c1)
        with sqlite3.connect(self.db) as conn:
            conn.execute("CREATE TRIGGER sqliteXhidden AFTER INSERT ON runs BEGIN DELETE FROM runs; END")
        self.cli('trend','--db',self.db,*BASE,ok=False)
        self.record('b',T2,'--coverage',self.c2,ok=False)
        with sqlite3.connect(self.db) as conn:
            self.assertEqual(conn.execute('SELECT count(*) FROM runs').fetchone()[0],1)
            conn.execute('DROP TRIGGER sqliteXhidden')
            conn.execute('UPDATE runs SET coverage=?',('['*1500+']'*1500,))
        err = self.cli('trend','--db',self.db,*BASE,ok=False)
        self.assertNotIn('Traceback',err)

    def test_tampered_stored_aggregate_rejected(self):
        self.record('a',T1,'--coverage',self.c1)
        with sqlite3.connect(self.db) as conn:
            conn.execute('UPDATE runs SET coverage=?',('{"state":"observed","format":"lcov","covered":4,"measured":2,"files":1}',))
        self.cli('trend','--db',self.db,*BASE,ok=False)

    def test_parallel_writer_serialization(self):
        def cmd(run, report):
            return [sys.executable,'-B','-m','coverwhy_history','record','--db',str(self.db),*BASE,
                    '--run-id',run,'--commit',SHA1,'--observed-at',T1,'--coverage',str(report)]
        writers = [subprocess.Popen(cmd('run'+str(i), self.c1),stdout=subprocess.PIPE,stderr=subprocess.PIPE,text=True) for i in range(4)]
        for writer in writers:
            out,err = writer.communicate(timeout=20)
            self.assertEqual(writer.returncode,0,out+err)
        self.assertEqual(len(self.trend()['rows']),4)
        conflicting = [subprocess.Popen(cmd('conflict', report),stdout=subprocess.PIPE,stderr=subprocess.PIPE,text=True) for report in (self.c1,self.c2)]
        for writer in conflicting:
            writer.communicate(timeout=20)
        self.assertEqual(sorted(writer.returncode for writer in conflicting),[0,2])
        self.assertEqual(len(self.trend()['rows']),5)
        for suffix in (*history._SIDECAR_SUFFIXES,history._LOCK_SUFFIX):
            self.assertFalse(Path(str(self.db)+suffix).exists())

    @unittest.skipIf(sys.platform.startswith('win'),'symbolic link creation may require Windows privilege')
    def test_symlink_and_hardlink_input_rejected(self):
        symlink = self.root/'linked.xml'
        symlink.symlink_to(self.t1)
        self.record('a',T1,'--tests',symlink,ok=False)
        db_link = self.root/'linked.sqlite'
        db_link.symlink_to(self.db)
        self.cli('trend','--db',db_link,*BASE,ok=False)
        db_alias = self.root/'alias.info'
        import os
        os.link(self.db,db_alias)
        self.record('a',T1,'--coverage',db_alias,ok=False)
        self.cli('trend','--db',self.db,*BASE,ok=False)
        db_alias.unlink()
        self.assertEqual(self.trend()['rows'],[])

    def test_time_window_and_deterministic_order(self):
        self.record('b',T2,'--coverage',self.c2)
        self.record('a',T1,'--coverage',self.c1)
        self.record('c',T3,'--coverage',self.c2)
        trend = self.trend('--since',T1,'--until',T3)
        self.assertEqual([r['run_id'] for r in trend['rows']],['a','b'])
        self.assertEqual(trend,self.trend('--since',T1,'--until',T3))
        self.cli('trend','--db',self.db,*BASE,'--limit','1001',ok=False)
        self.cli('trend','--db',self.db,*BASE,'--since',T3,'--until',T1,ok=False)

    def test_unidentifiable_or_duplicate_test_records_not_clean(self):
        rpt = self.write('dup.xml','<testsuite name="s" tests="2"><testcase name="a" classname="c"/><testcase name="a" classname="c"/></testsuite>')
        row = self.record('a',T1,'--tests',rpt,'--complete')['observation']
        self.assertEqual(row['tests']['state'],'incomplete')
        self.assertEqual(row['tests']['duplicate_identities'],1)


if __name__ == '__main__':
    unittest.main()
