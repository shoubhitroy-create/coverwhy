"""Native Git + paired report regression oracles via the actual CLI."""
import json
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest
from xml.sax.saxutils import quoteattr


MODULE_ROOT = Path(__file__).resolve().parent


def lcov(reports):
    return ''.join('SF:' + path + '\n' + ''.join(f'DA:{line},{hit}\n' for line, hit in lines.items())
                   + f'LF:{len(lines)}\nLH:{sum(bool(h) for h in lines.values())}\nend_of_record\n'
                   for path, lines in reports.items())


def cobertura(reports):
    return ('<coverage><packages><package><classes>' + ''.join(
        f'<class filename={quoteattr(path)} name={quoteattr(path)}><lines>' + ''.join(
        f'<line number="{line}" hits="{hit}"/>' for line, hit in lines.items()) + '</lines></class>'
        for path, lines in reports.items()) + '</classes></package></packages></coverage>')


@unittest.skipUnless(shutil.which('git'), 'requires local Git')
class IndirectCoverageCLI(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name).resolve()
        self.repo = self.root / 'repo'
        self.repo.mkdir()
        self.git('init', '-q')
        self.git('config', 'user.email', 'fixture@example.invalid')
        self.git('config', 'user.name', 'Fixture')
        (self.repo / 'src').mkdir()
        self.path = 'src/app.js'
        (self.repo / self.path).write_text('alpha\nbeta\ngamma\ndelta\n')
        (self.repo / 'unchanged.js').write_text('existing\n')
        self.git('add', '.')
        self.git('commit', '-qm', 'base')
        self.base = self.git('rev-parse', 'HEAD').strip()
        (self.repo / self.path).write_text('new\nalpha\nbeta\ngamma\ndelta\n')
        self.git('add', '.')
        self.git('commit', '-qm', 'head')
        self.head = self.git('rev-parse', 'HEAD').strip()
        self.old = {self.path: {1: 1, 2: 1, 3: 0, 4: 1}, 'unchanged.js': {1: 1}}
        self.new = {self.path: {1: 1, 2: 1, 3: 0, 4: 1, 5: 1}, 'unchanged.js': {1: 1}}

    def git(self, *args):
        return subprocess.check_output(['git', '-C', str(self.repo), *args], text=True)

    def run_cli(self, fmt='lcov', old=None, new=None, extra=(), gate='0', expected=1, raw_old=None, raw_new=None):
        encoder = lcov if fmt == 'lcov' else cobertura
        a, b = self.root / 'base.report', self.root / 'head.report'
        a.write_text(raw_old if raw_old is not None else encoder(self.old if old is None else old), encoding='utf-8')
        b.write_text(raw_new if raw_new is not None else encoder(self.new if new is None else new), encoding='utf-8')
        args = [sys.executable, '-m', 'coverwhy', str(a), str(b), '--format', fmt,
                '--git-root', str(self.repo), '--git-mode', 'committed', '--git-base', self.base,
                '--git-head', self.head, '--json', '--indirect-coverage']
        if gate is not None:
            args += ['--max-indirect-loss', gate]
        result = subprocess.run(args + list(extra), cwd=MODULE_ROOT, capture_output=True, text=True)
        self.assertEqual(result.returncode, expected, result.stderr + result.stdout[:1000])
        if expected != 2:
            return json.loads(result.stdout)
        return result.stderr

    def test_oracle_shifted_untouched_losses_even_when_project_rises(self):
        for fmt in ('lcov', 'cobertura'):
            with self.subTest(fmt=fmt):
                report = self.run_cli(fmt)
                evidence = report['indirect_coverage_evidence']
                self.assertEqual(evidence['status'], 'complete')
                self.assertEqual(evidence['complete_loss_count'], 1)
                self.assertFalse(evidence['report_provenance_verified'])
                self.assertEqual(evidence['counts']['compared'], 5)
                self.assertEqual(evidence['counts']['gained'], 1)
                self.assertEqual(evidence['counts']['added_reported'], 1)
                self.assertEqual(evidence['files'][0]['lost'], [{'old_line': 2, 'new_line': 3}])
                self.assertEqual(evidence['files'][0]['gained'], [{'old_line': 3, 'new_line': 4}])
                self.assertEqual(report['indirect_coverage_gate']['status'], 'fail')
                self.assertGreater(report['delta_pp'], 0)
                allowed = self.run_cli(fmt, gate='1', expected=0)
                self.assertEqual(allowed['indirect_coverage_gate']['status'], 'pass')

    def test_missing_measurement_is_not_loss_or_pass(self):
        new = {**self.new, self.path: {1: 1, 2: 1, 4: 1, 5: 1}}
        evidence = self.run_cli(new=new, gate='999999')['indirect_coverage_evidence']
        self.assertEqual(evidence['status'], 'inconclusive')
        self.assertIsNone(evidence['complete_loss_count'])
        self.assertEqual(evidence['counts']['no_longer_measured'], 1)
        self.assertEqual(evidence['counts']['lost'], 0)

    def test_missing_entire_unchanged_file_fails(self):
        evidence = self.run_cli(new={self.path: self.new[self.path]}, gate='999999')['indirect_coverage_evidence']
        self.assertEqual(evidence['counts']['no_longer_measured'], 1)
        self.assertEqual(evidence['status'], 'inconclusive')

    def test_loss_on_completely_unchanged_file(self):
        new = {**self.new, 'unchanged.js': {1: 0}}
        evidence = self.run_cli(new=new, gate='1')['indirect_coverage_evidence']
        self.assertEqual(evidence['complete_loss_count'], 2)
        self.assertEqual(evidence['files'][-1]['lost'], [{'old_line': 1, 'new_line': 1}])

    def test_path_outside_explicit_report_root_cannot_disappear(self):
        old = {'/different/' + path: value for path, value in self.old.items()}
        evidence = self.run_cli(old=old, extra=('--base-report-root', '/checkout'), gate='999999')['indirect_coverage_evidence']
        self.assertEqual(evidence['counts']['unmapped_report_paths'], 2)
        self.assertIsNone(evidence['complete_loss_count'])

    def test_distinct_exact_report_roots(self):
        old = {'/base/' + path: value for path, value in self.old.items()}
        new = {'/head/' + path: value for path, value in self.new.items()}
        evidence = self.run_cli(old=old, new=new, extra=('--base-report-root', '/base', '--head-report-root', '/head'))['indirect_coverage_evidence']
        self.assertEqual(evidence['complete_loss_count'], 1)

    def test_report_outside_source_line_bound_fails(self):
        new = {**self.new, 'unchanged.js': {2: 1}}
        evidence = self.run_cli(new=new, gate='999999')['indirect_coverage_evidence']
        self.assertEqual(evidence['counts']['unknown_files'], 1)
        self.assertIsNone(evidence['complete_loss_count'])

    def test_report_count_conflict_is_not_clean(self):
        raw = lcov(self.old).replace('LF:4', 'LF:5')
        evidence = self.run_cli(raw_old=raw, gate='999999')['indirect_coverage_evidence']
        self.assertTrue(evidence['report_uncertain'])
        self.assertIsNone(evidence['complete_loss_count'])

    def test_actual_deletion_and_introduction_not_indirect_loss(self):
        (self.repo / 'unchanged.js').unlink()
        (self.repo / 'new.js').write_text('new file\n')
        self.git('add', '-A')
        self.git('commit', '-qm', 'scope changed')
        self.head = self.git('rev-parse', 'HEAD').strip()
        evidence = self.run_cli(new={self.path: self.new[self.path], 'new.js': {1: 1}}, gate='1', expected=1)['indirect_coverage_evidence']
        self.assertEqual(evidence['counts']['deleted_reported'], 1)
        self.assertEqual(evidence['counts']['added_reported'], 2)
        self.assertEqual(evidence['counts']['lost'], 1)
        self.assertTrue(evidence['cross_path_identity_uncertain'])
        self.assertIsNone(evidence['complete_loss_count'])

    def test_deletion_without_new_paths_is_not_indirect_loss(self):
        (self.repo / 'unchanged.js').unlink()
        self.git('add', '-A')
        self.git('commit', '-qm', 'delete only')
        self.head = self.git('rev-parse', 'HEAD').strip()
        evidence = self.run_cli(new={self.path: self.new[self.path]}, gate='1', expected=0)['indirect_coverage_evidence']
        self.assertEqual(evidence['counts']['deleted_reported'], 1)
        self.assertFalse(evidence['cross_path_identity_uncertain'])
        self.assertEqual(evidence['complete_loss_count'], 1)

    def test_possible_rename_without_destination_measurement_is_inconclusive(self):
        (self.repo / 'unchanged.js').rename(self.repo / 'moved.js')
        self.git('add', '-A')
        self.git('commit', '-qm', 'move but no destination report')
        self.head = self.git('rev-parse', 'HEAD').strip()
        evidence = self.run_cli(new={self.path: self.new[self.path]}, gate='999999')['indirect_coverage_evidence']
        self.assertTrue(evidence['cross_path_identity_uncertain'])
        self.assertIsNone(evidence['complete_loss_count'])

    def test_lcov_disagreeing_paired_checksums_withhold_same_endpoint(self):
        import base64
        import hashlib
        self.head = self.base
        def checksum(text):
            return base64.b64encode(hashlib.md5(text.encode()).digest()).decode().rstrip("=")
        raw = lcov(self.old)
        baseline = raw.replace("DA:1,1", "DA:1,1," + checksum("existing"))
        candidate = raw.replace("DA:1,1", "DA:1,1," + checksum("different"))
        result = self.run_cli(raw_old=baseline, raw_new=candidate)
        evidence = result["indirect_coverage_evidence"]
        self.assertEqual(evidence["status"], "inconclusive")
        self.assertIsNone(evidence["complete_loss_count"])
        self.assertTrue(evidence["report_uncertain"])
        self.assertTrue(any("conflicting producer checksums" in row.get("reason", "") for row in evidence["files"]))
        okay = self.run_cli(raw_old=baseline, raw_new=baseline, expected=0)
        self.assertEqual(okay["indirect_coverage_evidence"]["complete_loss_count"], 0)
        okay = self.run_cli(raw_old=baseline, raw_new=raw, expected=0)
        self.assertEqual(okay["indirect_coverage_evidence"]["complete_loss_count"], 0)

    def test_lcov_checksum_comparison_follows_shifted_coordinates(self):
        old = lcov(self.old).replace("DA:2,1", "DA:2,1,same-beta")
        new = lcov(self.new).replace("DA:3,0", "DA:3,0,same-beta")
        result = self.run_cli(raw_old=old, raw_new=new, gate="1", expected=0)
        self.assertEqual(result["indirect_coverage_evidence"]["complete_loss_count"], 1)
        wrong = self.run_cli(raw_old=old, raw_new=new.replace("same-beta", "different"), gate="999999")
        self.assertIsNone(wrong["indirect_coverage_evidence"]["complete_loss_count"])

    def test_cobertura_declared_roots_cannot_alias_unrelated_repo_path(self):
        from xml.sax.saxutils import escape
        for name in ("shared.js", "src/a/shared.js", "src/b/shared.js"):
            file = self.repo / name
            file.parent.mkdir(parents=True, exist_ok=True)
            file.write_text(name + "\n")
        self.git("add", ".")
        self.git("commit", "-qm", "three distinct same-named sources")
        self.base = self.head = self.git("rev-parse", "HEAD").strip()
        raw = cobertura({"shared.js": {1: 1}})
        def source(path):
            return raw.replace("<packages>", "<sources><source>" + escape(str(path)) + "</source></sources><packages>")
        result = self.run_cli("cobertura", raw_old=source(self.repo / "src/a"),
                              raw_new=source(self.repo / "src/b"))
        evidence = result["indirect_coverage_evidence"]
        self.assertEqual(evidence["counts"]["no_longer_measured"], 1)
        self.assertEqual(evidence["counts"]["newly_measured"], 1)
        self.assertEqual([row["path"] for row in evidence["files"]], ["src/a/shared.js", "src/b/shared.js"])
        self.assertIsNone(evidence["complete_loss_count"])
        okay = self.run_cli("cobertura", raw_old=source(self.repo / "src/a"),
                            raw_new=source(self.repo / "src/a"), expected=0)
        self.assertEqual(okay["indirect_coverage_evidence"]["files"][0]["path"], "src/a/shared.js")
        # A trailing-space component cannot silently normalize into a real
        # tracked source: the existing portable path guard rejects it.
        error = self.run_cli("cobertura", raw_old=source(self.repo / "src/a "),
                             raw_new=source(self.repo / "src/a"), expected=2)
        self.assertIn("source failed bounded, unlinked source verification", error)

    def test_cobertura_distinct_checkout_roots_and_relative_root(self):
        base = cobertura({"app.js": self.old[self.path]})
        head = cobertura({"app.js": self.new[self.path]})
        def source(raw, root):
            return raw.replace("<packages>", "<sources><source>" + root + "</source></sources><packages>")
        result = self.run_cli("cobertura", raw_old=source(base, "/old/src"), raw_new=source(head, "/new/src"),
                              extra=("--base-report-root", "/old", "--head-report-root", "/new"))
        self.assertEqual(result["indirect_coverage_evidence"]["complete_loss_count"], 1)
        result = self.run_cli("cobertura", raw_old=source(base, "src"), raw_new=source(head, "src"))
        self.assertEqual(result["indirect_coverage_evidence"]["complete_loss_count"], 1)
        result = self.run_cli("cobertura", raw_old=source(base, "/different/src"), raw_new=source(head, "src"))
        self.assertIsNone(result["indirect_coverage_evidence"]["complete_loss_count"])
        self.assertEqual(result["indirect_coverage_evidence"]["counts"]["unmapped_report_paths"], 1)

    def test_cobertura_current_checkout_and_windows_style_roots(self):
        base, head = cobertura(self.old), cobertura(self.new)
        def source(raw, root):
            return raw.replace("<packages>", "<sources><source>" + root + "</source></sources><packages>")
        ordinary = self.run_cli("cobertura", raw_old=source(base, "."), raw_new=source(head, "."))
        self.assertEqual(ordinary["indirect_coverage_evidence"]["complete_loss_count"], 1)
        base = cobertura({"app.js": self.old[self.path]})
        head = cobertura({"app.js": self.new[self.path]})
        result = self.run_cli("cobertura", raw_old=source(base, r"C:\old\src"),
                              raw_new=source(head, r"D:\new\src"),
                              extra=("--normalize-separators", "--base-report-root", r"C:\old",
                                     "--head-report-root", r"D:\new"))
        self.assertEqual(result["indirect_coverage_evidence"]["complete_loss_count"], 1)
        result = self.run_cli("cobertura",
                              raw_old=source(cobertura({"/old/src/app.js": self.old[self.path]}), "/other"),
                              raw_new=source(cobertura({"/new/src/app.js": self.new[self.path]}), "/other"),
                              extra=("--base-report-root", "/old", "--head-report-root", "/new"))
        self.assertEqual(result["indirect_coverage_evidence"]["complete_loss_count"], 1)

    def test_cobertura_distinct_declared_roots_cannot_guess(self):
        raw = cobertura(self.old)
        self.head = self.base
        raw = raw.replace("<packages>", "<sources><source>.</source><source>src</source></sources><packages>")
        result = self.run_cli("cobertura", raw_old=raw, raw_new=raw)
        self.assertIsNone(result["indirect_coverage_evidence"]["complete_loss_count"])
        self.assertEqual(result["indirect_coverage_evidence"]["counts"]["unmapped_report_paths"], 4)

    def test_cobertura_method_class_hit_conflict_withheld_only_in_paired_review(self):
        from cobertura import parse_cobertura_lines
        self.head = self.base
        def report(class_hit):
            return (
                '<coverage><packages><package><classes><class filename="unchanged.js">'
                '<methods><method><lines><line number="1" hits="1"/></lines></method></methods>'
                '<lines><line number="1" hits="' + str(class_hit) + '"/></lines>'
                '</class></classes></package></packages></coverage>'
            )
        old, new = report(1), report(0)
        _, lines, uncertain = parse_cobertura_lines(new.encode())
        self.assertEqual(lines, {"unchanged.js": {1: True}})  # ordinary union behavior unchanged
        self.assertFalse(uncertain)
        result = self.run_cli("cobertura", raw_old=old, raw_new=new, gate="999999")
        self.assertIsNone(result["indirect_coverage_evidence"]["complete_loss_count"])
        self.assertTrue(result["indirect_coverage_evidence"]["report_uncertain"])
        self.assertEqual(result["indirect_coverage_evidence"]["counts"]["unknown_files"], 1)
        clean = self.run_cli("cobertura", raw_old=old, raw_new=old, expected=0)
        self.assertEqual(clean["indirect_coverage_evidence"]["complete_loss_count"], 0)

    def test_cobertura_method_only_identity_missing_from_class_map_withheld(self):
        from cobertura import parse_cobertura_lines
        self.head = self.base

        def report(method_hit):
            return (
                '<coverage lines-valid="1" lines-covered="1" line-rate="1">'
                '<packages><package><classes><class filename="src/app.js">'
                '<methods><method><lines><line number="2" hits="' + str(method_hit) + '"/>'
                '</lines></method></methods><lines><line number="1" hits="1"/></lines>'
                '</class></classes></package></packages></coverage>'
            )

        old, new = report(1), report(0)
        for data in (old, new):
            profile, lines, uncertain = parse_cobertura_lines(data.encode())
            self.assertEqual(lines, {"src/app.js": {1: True}})  # legacy class-only map
            self.assertEqual(profile.files, {"src/app.js": (1, 1)})
            self.assertFalse(profile.notes or profile.incomplete or uncertain)
        for base in (old, new):  # positive and zero omitted method records both have unknown identity
            result = self.run_cli("cobertura", raw_old=base, raw_new=new, gate="0")
            evidence = result["indirect_coverage_evidence"]
            self.assertEqual(evidence["status"], "inconclusive")
            self.assertIsNone(evidence["complete_loss_count"])
            self.assertTrue(evidence["report_uncertain"])
            self.assertEqual(evidence["counts"]["unknown_files"], 1)
            self.assertEqual(result["indirect_coverage_gate"]["status"], "fail")

        # A genuinely method-only report has no contradictory class map,
        # so the established method fallback and mapped loss remain usable.
        def method_fallback(data, hit):
            return data.replace('<lines><line number="1" hits="1"/></lines>', '') \
                       .replace('lines-covered="1" line-rate="1"',
                                f'lines-covered="{hit}" line-rate="{hit}"')
        base, head = method_fallback(old, 1), method_fallback(new, 0)
        _, lines, uncertain = parse_cobertura_lines(base.encode())
        self.assertEqual(lines, {"src/app.js": {2: True}})
        self.assertFalse(uncertain)
        okay = self.run_cli("cobertura", raw_old=base, raw_new=head, gate="1", expected=0)
        self.assertEqual(okay["indirect_coverage_evidence"]["complete_loss_count"], 1)
        self.assertEqual(okay["indirect_coverage_gate"]["status"], "pass")

    def test_entirely_new_measured_lines_cannot_certify_indirect_gate(self):
        report = self.run_cli(old={self.path: self.old[self.path]},
                              new={self.path: {1: 1}}, gate='999999')
        evidence = report['indirect_coverage_evidence']
        self.assertEqual(evidence['counts']['compared'], 0)
        self.assertIsNone(evidence['complete_loss_count'])
        self.assertEqual(report['indirect_coverage_gate']['status'], 'fail')

    def test_same_native_endpoint_reports_can_detect_indirect_loss(self):
        self.head = self.base
        new = {**self.old, self.path: {1: 0, 2: 1, 3: 1, 4: 1}}
        evidence = self.run_cli(new=new)['indirect_coverage_evidence']
        self.assertEqual(evidence['complete_loss_count'], 1)
        self.assertEqual(evidence['files'][0]['lost'], [{'old_line': 1, 'new_line': 1}])

    def test_fabricated_patch_receipt_rejected_by_reacquisition(self):
        from dataclasses import replace
        from hashlib import sha256
        from coverwhy_git_diff import acquire_git_diff
        from coverwhy_line_diff import compare_indirect_coverage
        patch = acquire_git_diff(self.repo, mode='committed', base=self.base, head=self.head)
        fake = replace(patch, text='', sha256=sha256(b'').hexdigest())
        with self.assertRaisesRegex(ValueError, 'does not match immutable Git endpoints'):
            compare_indirect_coverage(lcov(self.old).encode(), lcov(self.new).encode(), 'lcov',
                                      acquisition=fake, repo_root=self.repo)

    def test_binary_patch_never_certifies_existing_line_coverage(self):
        (self.repo / '.gitattributes').write_text('src/app.js -diff\n')
        (self.repo / self.path).write_text('new\nalpha\nbeta\ngamma\ndelta changed\n')
        self.git('add', '.')
        self.git('commit', '-qm', 'opaque')
        self.head = self.git('rev-parse', 'HEAD').strip()
        report = self.run_cli(gate='999999')
        evidence = report['indirect_coverage_evidence']
        self.assertIsNone(evidence['complete_loss_count'])
        self.assertEqual(evidence['counts']['unknown_files'], 1)

    def test_unrecognized_file_path_never_accepts_suffix_guess(self):
        new = {**self.new, 'app.js': self.new[self.path]}
        del new[self.path]
        evidence = self.run_cli(new=new, gate='999999')['indirect_coverage_evidence']
        self.assertEqual(evidence['counts']['unknown_files'], 1)
        self.assertIsNone(evidence['complete_loss_count'])

    def test_invalid_limit_and_partial_selection_rejected(self):
        for gate in ('-1', '1.5', 'Infinity', '1000000'):
            self.run_cli(gate=gate, expected=2)
        for option in (('--diff-exclude', 'src/*'), ('--detect-renames',)):
            self.run_cli(extra=option, expected=2)

    def test_advisory_does_not_change_exit_code_and_does_not_claim_clean(self):
        result = self.run_cli(gate=None, expected=0)
        self.assertEqual(result['indirect_coverage_evidence']['complete_loss_count'], 1)
        self.assertNotIn('indirect_coverage_gate', result)


if __name__ == '__main__':
    unittest.main()
