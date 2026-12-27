"""Exact branch OR through candidate-only CLI, native producer shards and Git."""
from hashlib import sha256
import json
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest

ROOT = Path(__file__).resolve().parent
FIX = ROOT / "examples/branch-line-adapters/shards"
REV = "0a3342cb63d34d81ff69f3856da4f179ac8c36ee"
CONFIG = sha256(b"coverage.py 7.18.1 branch-enabled controlled experiment").hexdigest()


class BranchOrCLI(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        self.receipts = self.root / "attestations.json"

    def inputs(self, fmt):
        ext = "json" if fmt == "coverage-py" else "lcov"
        return [FIX / f"shard-{part}.{ext}" for part in ("a", "b")]

    def attest(self, reports, revision=REV):
        data = [dict(report_sha256=sha256(path.read_bytes()).hexdigest(), source_revision=revision,
                     configuration_sha256=CONFIG, producer="coverage.py 7.18.1") for path in reports]
        self.receipts.write_text(json.dumps(data))
        return data

    def run_cli(self, reports, fmt, *extra, source=True, native=None, attest=True):
        command = [sys.executable, "-B", str(ROOT / "coverwhy_candidate_diff.py"),
                   *map(str, reports), "--format", fmt, "--json", "--min-changed-branch-coverage", "100"]
        if len(reports) > 1:
            command += ["--same-revision-and-config"]
        if attest and len(reports) > 1:
            command += ["--branch-shard-attestations", str(self.receipts)]
        if native is None:
            command += ["--diff", str(FIX / "patch.diff")]
            if source:
                command += ["--source-root", str(FIX)]
        else:
            repo, base, head = native
            command += ["--git-root", str(repo), "--git-mode", "committed", "--git-base", base, "--git-head", head]
            if source:
                command += ["--source-root", str(repo)]
        return subprocess.run(command + list(extra), capture_output=True, text=True)

    def result(self, proc, expected):
        self.assertEqual(proc.returncode, expected, proc.stderr)
        return json.loads(proc.stdout)

    def test_native_identity_or_both_formats(self):
        for fmt in ("coverage-py", "lcov"):
            reports = self.inputs(fmt)
            self.attest(reports)
            for report in reports:
                single = self.result(self.run_cli([report], fmt), 1)
                self.assertEqual(single["changed_branch_gate"]["covered"], 1)
            merged = self.result(self.run_cli(reports, fmt, "--min-changed-coverage", "100"), 0)
            branch = merged["changed_branch_evidence"]
            self.assertEqual((merged["changed_branch_gate"]["covered"], merged["changed_branch_gate"]["measured"]), (2, 2))
            self.assertFalse(branch["merge_attestation"]["independently_verified"])
            self.assertEqual(branch["merge_attestation"]["report_sha256"], sorted(sha256(p.read_bytes()).hexdigest() for p in reports))
            self.assertFalse(merged["report_provenance_verified"])
            single = self.result(self.run_cli([FIX / ("combined.json" if fmt == "coverage-py" else "combined.lcov")], fmt), 0)
            self.assertEqual(single["changed_branch_evidence"]["counts"], branch["counts"])

    def test_invalid_or_absent_attestation(self):
        reports = self.inputs("lcov")
        self.assertEqual(self.run_cli(reports, "lcov", attest=False).returncode, 2)
        data = self.attest(reports)
        for field, bad in (("report_sha256", "0" * 64), ("source_revision", "0" * 40),
                           ("configuration_sha256", "0" * 64), ("producer", "different")):
            with self.subTest(field=field):
                changed = [dict(v) for v in data]
                changed[1][field] = bad
                self.receipts.write_text(json.dumps(changed))
                self.assertEqual(self.run_cli(reports, "lcov").returncode, 2)
        self.receipts.write_text('[]')
        self.assertEqual(self.run_cli(reports, "lcov").returncode, 2)

    def test_unknown_source_and_filtered_scope(self):
        reports = self.inputs("lcov")
        self.attest(reports)
        result = self.result(self.run_cli(reports, "lcov", source=False), 1)
        self.assertIsNone(result["changed_branch_evidence"]["coverage_percent"])
        result = self.result(self.run_cli(reports, "lcov", "--diff-include", "app.py"), 0)
        self.assertEqual(result["diff_scope"]["selected"]["entries"], 1)
        result = self.result(self.run_cli(reports, "lcov", "--diff-exclude", "app.py"), 1)
        self.assertEqual(result["diff_scope"]["selected"]["entries"], 0)
        self.assertEqual(result["changed_branch_gate"]["status"], "fail")
        self.assertIsNone(result["changed_branch_evidence"]["coverage_percent"])

    def test_aggregate_formats_and_normalization_rejected(self):
        reports = self.inputs("lcov")
        self.attest(reports)
        for fmt in ("cobertura", "jacoco", "clover"):
            self.assertEqual(self.run_cli(reports, fmt).returncode, 2)
        self.assertEqual(self.run_cli(reports, "lcov", "--normalize-separators").returncode, 2)
        self.assertEqual(self.run_cli(reports, "lcov", "--report-root", "/one", "--report-root", "/two").returncode, 2)

    @unittest.skipUnless(shutil.which("git"), "native Git is required")
    def test_native_immutable_revision_receipt_binding(self):
        repo = self.root / "repo"
        repo.mkdir()
        def g(*args):
            return subprocess.check_output(["git", "-C", str(repo), *args], text=True).strip()
        g("init", "-q"); g("config", "user.name", "fixture"); g("config", "user.email", "fixture@example.invalid")
        g("config", "core.autocrlf", "false")
        data = (FIX / "app.py").read_bytes()
        (repo / "app.py").write_bytes(data.replace(b'if choice == "yes"', b'if choice == "old"'))
        g("add", "."); g("commit", "-qm", "base")
        base = g("rev-parse", "HEAD")
        (repo / "app.py").write_bytes(data)
        g("add", "."); g("commit", "-qm", "head")
        head = g("rev-parse", "HEAD")
        reports = self.inputs("coverage-py")
        self.attest(reports)
        self.assertEqual(self.run_cli(reports, "coverage-py", native=(repo, base, head)).returncode, 2)
        self.attest(reports, head)
        result = self.result(self.run_cli(reports, "coverage-py", native=(repo, base, head)), 0)
        self.assertEqual(result["changed_branch_evidence"]["merge_attestation"]["source_revision"], head)
        self.assertEqual(result["git_patch"]["head_commit"], head)
        self.assertFalse(result["git_patch"]["report_provenance_verified"])
