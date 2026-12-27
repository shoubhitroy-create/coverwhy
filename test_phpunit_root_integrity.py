"""Explicit roots must never create false matches in advisory or combined comparisons."""
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

import coverwhy_triage
import testhealth


def _xml(rows):
    records = ''.join(
        f'<testcase name="{name}" file="{filename}" class="Tests\\CalcTest" '
        f'classname="Tests.CalcTest" assertions="1">{outcome}</testcase>'
        for name, filename, outcome in rows)
    return ('<testsuites><testsuite name=""><testsuite name="Tests\\CalcTest">'
            + records + '</testsuite></testsuite></testsuites>')


class RootIntegrity(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        self.base = self.root / 'base.xml'
        self.head = self.root / 'head.xml'
        self.coverage = self.root / 'coverage.out'
        self.coverage.write_text('mode: set\nx.go:1.1,1.2 1 1\n', encoding='utf-8')

    def invoke(self, command, base=None, head=None):
        reports = [str(base or self.base), str(head or self.head)]
        args = (reports if command == 'compare' else
                ['--tests', *reports, '--coverage', str(self.coverage), str(self.coverage)])
        return subprocess.run(
            [sys.executable, '-B', '-m', 'testhealth', command, *args,
             '--base-file-root', '/base', '--head-file-root', '/head', '--json'],
            capture_output=True, text=True, check=False)

    def test_valid_distinct_roots_still_match(self):
        self.base.write_text(_xml([('a', '/base/x.php', '')]), encoding='utf-8')
        self.head.write_text(_xml([('a', '/head/x.php', '<failure/>')]), encoding='utf-8')
        for cmd in ('compare', 'changes'):
            result = self.invoke(cmd)
            self.assertEqual(result.returncode, 0)
            parsed = json.loads(result.stdout)
            parsed = parsed.get('tests', parsed)
            self.assertEqual(parsed['matched'], 1)
            self.assertEqual(parsed['counts']['newly_failing'], 1)

    def test_distinct_relative_paths_with_same_basename_still_match(self):
        self.base.write_text(_xml([('a', '/base/one/x.php', ''), ('a', '/base/two/x.php', '')]),
                             encoding='utf-8')
        self.head.write_text(_xml([('a', '/head/one/x.php', '<failure/>'),
                                   ('a', '/head/two/x.php', '')]), encoding='utf-8')
        for cmd in ('compare', 'changes'):
            result = self.invoke(cmd)
            self.assertEqual(result.returncode, 0)
            parsed = json.loads(result.stdout)
            parsed = parsed.get('tests', parsed)
            self.assertEqual(parsed['matched'], 2)
            self.assertEqual(parsed['counts']['newly_failing'], 1)

    def test_alias_collision_with_distinct_names_is_rejected(self):
        self.base.write_text(_xml([('a', '/base/x.php', ''), ('b', 'x.php', '<failure/>')]),
                             encoding='utf-8')
        self.head.write_text(_xml([('a', 'x.php', ''), ('b', '/head/x.php', '')]), encoding='utf-8')
        for cmd in ('compare', 'changes'):
            result = self.invoke(cmd)
            self.assertEqual(result.returncode, 2)
            self.assertIn('distinct file paths collide', result.stderr)
            self.assertFalse(result.stdout)

    def test_noncanonical_path_under_root_rejected(self):
        self.base.write_text(_xml([('a', '/base/a/../x.php', '')]), encoding='utf-8')
        self.head.write_text(_xml([('a', '/head/a/../x.php', '<failure/>')]), encoding='utf-8')
        for cmd in ('compare', 'changes'):
            result = self.invoke(cmd)
            self.assertEqual(result.returncode, 2)
            self.assertIn('file path under declared root is not canonical', result.stderr)
            self.assertFalse(result.stdout)

    def test_cross_file_alias_in_directory_is_rejected_not_partial(self):
        folder = self.root / 'reports'
        folder.mkdir()
        (folder / '001.xml').write_text(_xml([('a', '/base/x.php', '')]), encoding='utf-8')
        (folder / '002.xml').write_text(_xml([('b', 'x.php', '<failure/>')]), encoding='utf-8')
        self.head.write_text(_xml([('a', '/head/x.php', ''), ('b', '/head/x.php', '')]), encoding='utf-8')
        with self.assertRaisesRegex(testhealth.ReportError, 'distinct file paths collide'):
            coverwhy_triage.read_run(folder, file_root='/base')
        for cmd in ('compare', 'changes'):
            result = self.invoke(cmd, base=folder)
            self.assertEqual(result.returncode, 2)
            self.assertIn('distinct file paths collide', result.stderr)
            self.assertFalse(result.stdout)
