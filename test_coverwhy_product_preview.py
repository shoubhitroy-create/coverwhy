from pathlib import Path
import json
import subprocess
import sys
import unittest

ROOT = Path(__file__).resolve().parent


def cli(*args):
    return subprocess.run([sys.executable, "-m", "coverwhy_product_preview", *map(str, args)],
                          cwd=ROOT, capture_output=True, text=True, timeout=25)


class ProductPreviewTests(unittest.TestCase):
    def test_demo_sections_and_symbol_evidence(self):
        run = cli("demo")
        self.assertEqual(run.returncode, 0, run.stderr)
        self.assertIn("BSS 32 -> 4128 (+4096)", run.stdout)
        self.assertIn("16 -> 4096 (+4080)", run.stdout)
        self.assertIn("not a complete file size", run.stdout)
        self.assertIn("No executable was run", run.stdout)
        self.assertNotIn("app.c", run.stdout)

    def test_original_report_demo_still_dispatched(self):
        r = cli("report-demo")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn("Only in candidate: 1; only in base: 1", r.stdout)

    def test_representative_saved_input_workflows(self):
        cases = [
            ("terraform","compare","examples/tfplan/base.json","examples/tfplan/candidate.json"),
            ("footprint","--format","esbuild","examples/footprint/esbuild-before.json","examples/footprint/esbuild-after.json"),
            ("footprint","--format","manifest","examples/footprint/manifest-before.json","examples/footprint/manifest-after.json"),
            ("migrations","examples/migrations/base.json","examples/migrations/candidate.json","--squawk-json","examples/migrations/squawk-example.json"),
            ("snapshots","json","examples/snapshot-changes/base.json","examples/snapshot-changes/candidate.json","--mask","/request_id"),
            ("sbom","examples/sbom-changes/cyclonedx-before.json","examples/sbom-changes/cyclonedx-after.json"),
            ("sbom","examples/sbom-changes/spdx-before.json","examples/sbom-changes/spdx-after.json","--license-policy","examples/sbom-changes/license-policy.json"),
            ("binary","sections","examples/binary-sizes/before.size.txt","examples/binary-sizes/after.size.txt"),
            ("binary","symbols","examples/binary-sizes/before.nm.txt","examples/binary-sizes/after.nm.txt"),
            ("binary","oci","examples/binary-sizes/oci-schema-example.json","examples/binary-sizes/oci-candidate-synthetic.json"),
            ("kubernetes","compare","examples/kube-changes/base.json","examples/kube-changes/candidate.json"),
            ("quality","examples/diagnostic-context/ruff-before.json","examples/diagnostic-context/ruff-after.json","--format","ruff"),
        ]
        for args in cases:
            with self.subTest(args=args):
                result = cli(*args, "--json")
                self.assertEqual(result.returncode,0,result.stderr)
                self.assertIsInstance(json.loads(result.stdout),dict)

    def test_additional_saved_evidence_routes(self):
        cases = [
            ("typecheck","examples/typecheck-preview/before.jsonl","examples/typecheck-preview/after.jsonl",
             "--format","mypy","--base-exit-code","0","--candidate-exit-code","1"),
            ("statbench","--format","hyperfine","examples/statbench/hyperfine-before.json","examples/statbench/hyperfine-after.json",
             "--effect-threshold","10","--environment","examples/statbench/declared-same.json"),
            ("statbench","--format","benchstat","examples/statbench/benchstat-demo.csv","--effect-threshold","10"),
            ("contracts","summarize","--report","oasdiff-changelog=examples/contract-reports/oasdiff-candidate.json",
             "--report","buf-breaking=examples/contract-reports/buf-candidate.jsonl"),
            ("contracts","compare","--format","oasdiff-changelog","examples/contract-reports/oasdiff-base.json",
             "examples/contract-reports/oasdiff-candidate.json","--same-scope"),
            ("security-policy","examples/security-policy/before.json","examples/security-policy/after.json",
             "--only-fixable","--suppressions","examples/security-policy/suppressions.json","--as-of","2026-12-26",
             "--attest-comparable-scope"),
            ("lock-integrity","npm-check","examples/lock-integrity/npm/package.json","examples/lock-integrity/npm/package-lock.json"),
            ("lock-integrity","cargo-graph","examples/lock-integrity/cargo-metadata.json"),
        ]
        for args in cases:
            with self.subTest(args=args):
                report=cli(*args,"--json")
                self.assertEqual(report.returncode,0,report.stderr)
                self.assertIsInstance(json.loads(report.stdout),dict)

    def test_lock_toml_runtime_compatibility_is_explicit(self):
        result=cli("lock-integrity","uv-compare","examples/lock-integrity/base.uv.lock",
                   "examples/lock-integrity/candidate.uv.lock","--json")
        if sys.version_info < (3,11):
            self.assertEqual(result.returncode,2)
            self.assertEqual(json.loads(result.stdout)["status"],"inconclusive")
            self.assertIn("3.11",json.loads(result.stdout)["error"])
        else:
            self.assertEqual(result.returncode,0,result.stderr)
            self.assertIsInstance(json.loads(result.stdout),dict)

    def test_all_commands_have_help(self):
        summary=cli("--help")
        self.assertEqual(summary.returncode,0)
        for command in ("dependencies","benchmark","api","quality","security","changes",
                        "terraform","footprint","migrations","snapshots","sbom","binary","kubernetes","typecheck","statbench","contracts","lock-integrity","security-policy"):
            self.assertIn(command,summary.stdout)
            self.assertEqual(cli(command,"--help").returncode,0)


if __name__ == "__main__":
    unittest.main()
