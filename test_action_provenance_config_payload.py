"""Adversarial coverage of the Action's configuration-payload hash binding."""
import copy
import hashlib
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest

import baseline

ROOT = Path(__file__).resolve().parent
CONFIG_FIELDS = ("schema_version", "language", "format", "unit", "metric", "toolchain",
                 "test_command", "config_files", "exclude", "extra")
PRIVATE = "PRIVATE-CONFIG-VALUE-NEVER-PRINT"


class ActionProvenanceConfigPayloadTests(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.root = Path(directory.name)
        self.config_a = self.root / "a.cfg"
        self.config_z = self.root / "z-é.cfg"
        self.config_a.write_bytes(b"")
        self.config_z.write_bytes(b"example configuration\n")
        self.input, self.manifests = self.make_pair("go", "base.out", "head.out")

    def make_pair(self, fmt, base_name, head_name, *, command='go test "a  b"\t./...'):
        config = dict(fmt=fmt, toolchain=" compiler v1  ", test_command=command,
                      config_files=[self.config_z, self.config_a], config_root=self.root,
                      exclude=["z/*", "a/*", "z/*", ""], extra={"mode": "0", "café": "a\nb"})
        config_hash, _ = baseline.compute_config_hash(**config)
        inputs = dict(REQUIRE_PROVENANCE="true", FORMAT=fmt, MANIFEST_REPOSITORY="example/project",
                      MANIFEST_CONFIG_HASH=config_hash.upper())
        manifests = {}
        for name, side, commit in ((base_name, "BASE", "a"*40), (head_name, "HEAD", "b"*40)):
            report = self.root / name
            manifest = self.root / (name + ".manifest.json")
            shutil.copyfile(ROOT / "examples" / name, report)
            saved = baseline.create_baseline_manifest(report_path=report, manifest_path=manifest,
                                                       repository="example/project", commit_sha=commit, **config)
            self.assertEqual(saved["config_hash"], config_hash)
            manifests[side] = saved
            inputs.update({side: str(report), side + "_MANIFEST": str(manifest), side + "_COMMIT": commit})
        return inputs, manifests

    def run_action(self, inputs=None):
        inputs = self.input if inputs is None else inputs
        env = {key: value for key, value in os.environ.items() if not key.startswith("COVER_")}
        env.update({f"COVER_{key}": value for key, value in inputs.items()})
        output, markdown = self.root / "output.txt", self.root / "summary.md"
        output.write_text("")
        markdown.write_text("")
        env.update(GITHUB_OUTPUT=str(output), GITHUB_STEP_SUMMARY=str(markdown))
        result = subprocess.run([sys.executable, "-I", "-B", str(ROOT / "summary.py")],
                                env=env, cwd=self.root, capture_output=True, text=True, timeout=15)
        return result, dict(line.split("=", 1) for line in output.read_text().splitlines()), markdown.read_text()

    def save(self, side, value, inputs=None):
        inputs = self.input if inputs is None else inputs
        Path(inputs[side+"_MANIFEST"]).write_text(json.dumps(value), encoding="utf-8")

    def reject(self, inputs=None, reason="manifest configuration payload hash mismatch"):
        done, outputs, summary = self.run_action(inputs)
        self.assertEqual(done.returncode, 2, done.stderr)
        self.assertEqual(outputs, {"provenance_status": "failed"})
        self.assertIn(reason, done.stderr)
        self.assertIn("Coverage was not compared", summary)
        self.assertNotIn("## Test results", summary)
        self.assertNotIn("Traceback", done.stderr)
        self.assertNotIn(PRIVATE, done.stdout + done.stderr + summary)

    def test_valid_go_and_python_without_named_config_files(self):
        py, _ = self.make_pair("coverage-py", "python-base.json", "python-head.json", command="  pytest \t -q  ")
        self.config_a.unlink()
        self.config_z.unlink()
        for inputs in (self.input, py):
            with self.subTest(fmt=inputs["FORMAT"]):
                result, outputs, _ = self.run_action(inputs)
                self.assertEqual(result.returncode, 0, result.stderr)
                self.assertEqual(outputs["provenance_status"], "verified")
                self.assertIn("before_pct", outputs)

    def test_changed_valid_config_metadata_retaining_expected_fingerprint(self):
        for side in ("BASE", "HEAD"):
            original = self.manifests[side]
            different_files = copy.deepcopy(original["config_files"])
            different_files[1]["sha256"] = "f"*64
            for field, value in (("test_command", "go test ./smoke-only"),
                                 ("toolchain", PRIVATE),
                                 ("config_files", different_files),
                                 ("exclude", [PRIVATE]),
                                 ("extra", {"key": PRIVATE})):
                with self.subTest(side=side, field=field):
                    self.save(side, {**original, field: value})
                    self.reject()
            self.save(side, original)

    def test_missing_payload_fields(self):
        original = self.manifests["HEAD"]
        for field in ("config_files", "exclude", "extra", "toolchain", "test_command"):
            with self.subTest(field=field):
                altered = {key:value for key,value in original.items() if key != field}
                self.save("HEAD", altered)
                self.reject(reason="must be a string" if field in ("toolchain", "test_command")
                            else "manifest configuration metadata is missing, invalid or noncanonical")

    def test_malformed_metadata_rejected_even_if_consistently_rehashed(self):
        original = self.manifests["BASE"]
        files = original["config_files"]
        first = files[0]
        malformed = (
            ("test_command", " go  test ./... "),
            ("config_files", None), ("config_files", {}), ("config_files", [PRIVATE]),
            ("config_files", [{**first, "bytes": True}]),
            ("config_files", [{**first, "bytes": "0"}]),
            ("config_files", [{**first, "bytes": -1}]),
            ("config_files", [{**first, "bytes": baseline.MAX_REPORT_BYTES+1}]),
            ("config_files", [{**first, "sha256": PRIVATE}]),
            ("config_files", [{**first, "path": ""}]),
            ("config_files", [{**first, "unexpected": PRIVATE}]),
            ("config_files", [first, first]), ("config_files", list(reversed(files))),
            ("exclude", [False]), ("exclude", [""]), ("exclude", ["same", "same"]),
            ("exclude", ["z", "a"]), ("exclude", PRIVATE),
            ("extra", {"key": True}), ("extra", {"key": [PRIVATE]}), ("extra", []),
        )
        for field, value in malformed:
            with self.subTest(field=field, value=value):
                payload = {key: (value if key == field else original[key]) for key in CONFIG_FIELDS}
                digest = hashlib.sha256(json.dumps(payload, sort_keys=True, separators=(",", ":")).encode()).hexdigest()
                for side, row in self.manifests.items():
                    changed = {**row, field: value, "config_hash": digest,
                               "cache_key": baseline.build_cache_key(row["format"], digest, row["commit_sha"]),
                               "artifact_name": baseline.build_artifact_name(row["format"], digest, row["commit_sha"])}
                    self.save(side, changed)
                self.reject({**self.input, "MANIFEST_CONFIG_HASH": digest},
                            reason="manifest configuration metadata is missing, invalid or noncanonical")

    def test_legacy_action_contract_unchanged(self):
        result, outputs, summary = self.run_action({"BASE": self.input["BASE"], "HEAD": self.input["HEAD"]})
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertNotIn("provenance_status", outputs)
        self.assertNotIn("Coverage report provenance", summary)
        self.assertEqual((outputs["before_pct"], outputs["after_pct"]), ("40.00", "80.00"))


if __name__ == "__main__":
    unittest.main()
