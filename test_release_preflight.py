"""Release preflight tests use controlled evidence, never publish or create a real tag."""
from __future__ import annotations

import contextlib
import copy
import hashlib
import io
import json
import os
from pathlib import Path
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import patch

import release_preflight as pf

COMMIT = "a" * 40
TREE = "b" * 40
PUBLIC = "c" * 40
VERSION = "0.8.0rc2"
PUBLIC_VERSION = "0.7.1"
RUN = 12345
ATTEMPT = 2


def receipts():
    run = {"id": RUN, "run_attempt": ATTEMPT, "head_sha": COMMIT,
           "head_commit": {"id": COMMIT, "tree_id": TREE}, "event": "workflow_dispatch",
           "path": pf.WORKFLOW_PATH + "@reviewed-branch", "status": "in_progress", "conclusion": None,
           "repository": {"full_name": pf.REPOSITORY}, "head_repository": {"full_name": pf.REPOSITORY}}
    jobs = []
    for i, cell in enumerate(pf.CELLS, 1):
        jobs.append({"name": pf.JOB_PREFIX + cell, "id": i, "run_id": RUN, "head_sha": COMMIT,
                     "status": "completed", "conclusion": "success", "steps": [
                         {"name": name, "status": "completed", "conclusion": "success"} for name in pf.STEPS]})
    # The documented attempt-specific jobs response need not include the
    # run_attempt field on individual jobs. The review job itself is pending.
    jobs.append({"name": "Review exact preflight receipts (no release authorization)", "id": 13,
                 "status": "in_progress", "conclusion": None})
    return run, {"jobs": jobs, "total_count": len(jobs)}


class ReleaseReceiptTests(unittest.TestCase):
    def review(self, run, jobs):
        return pf.review_receipts(run, jobs, COMMIT, TREE, RUN, ATTEMPT)

    def test_complete_documented_receipts_remain_non_authorizing(self):
        run, jobs = receipts()
        result = self.review(run, jobs)
        self.assertEqual(result["required"], 12)
        self.assertEqual(result["reported_completed_verified"], 12)
        self.assertTrue(result["preflight_cells_complete"])
        self.assertFalse(result["release_authorized"])
        self.assertEqual(result["candidate_tree"], TREE)

    def test_missing_queued_failed_cancelled_skipped_steps_and_ambiguous_cells(self):
        run, jobs = receipts()
        entries = jobs["jobs"]
        entries[0]["status"] = "queued"
        entries[0]["conclusion"] = None
        entries[1]["conclusion"] = "failure"
        entries[2]["conclusion"] = "cancelled"
        entries[3]["conclusion"] = "skipped"
        entries[4]["steps"][0]["conclusion"] = "skipped"
        entries[5].pop("steps")
        entries[6]["steps"].append(copy.deepcopy(entries[6]["steps"][0]))
        dup = copy.deepcopy(entries[7]); dup["id"] = 99
        entries.append(dup)
        missing = entries.pop(8)["name"].removeprefix(pf.JOB_PREFIX)
        jobs["total_count"] = len(entries)
        info = self.review(run, jobs)
        mapping = {row["cell"]: row["status"] for row in info["cells"]}
        self.assertEqual(mapping["linux-py9"], "pending")
        self.assertEqual(mapping["linux-py10"], "failed")
        self.assertEqual(mapping["linux-py11"], "unverified")
        self.assertEqual(mapping["linux-py12"], "unverified")
        self.assertEqual(mapping["linux-py13"], "unverified")
        self.assertEqual(mapping["linux-py14"], "unverified")
        self.assertEqual(mapping["windows-py9"], "unverified")
        self.assertEqual(mapping["windows-py12"], "ambiguous")
        self.assertEqual(mapping[missing], "missing")
        self.assertEqual(info["reported_completed_verified"], 3)
        self.assertFalse(info["preflight_cells_complete"])
        self.assertFalse(info["release_authorized"])

    def test_wrong_job_run_head_attempt_and_truncation_reject(self):
        for field, value in (("head_sha", "d" * 40), ("run_id", RUN + 1), ("run_attempt", ATTEMPT - 1),
                             ("id", True), ("name", pf.JOB_PREFIX + "unknown")):
            run, jobs = receipts()
            jobs["jobs"][0][field] = value
            with self.subTest(field=field), self.assertRaises(pf.PreflightError):
                self.review(run, jobs)
        run, jobs = receipts(); jobs["jobs"][1]["id"] = jobs["jobs"][0]["id"]
        with self.assertRaises(pf.PreflightError): self.review(run, jobs)
        run, jobs = receipts(); jobs["total_count"] += 1
        with self.assertRaises(pf.PreflightError): self.review(run, jobs)

    def test_wrong_run_tree_repository_event_branch_workflow_and_attempt(self):
        for field, value in (("head_sha", "d" * 40), ("run_attempt", 1), ("id", RUN + 1),
                             ("head_commit", {"id": COMMIT, "tree_id": "d" * 40}),
                             ("path", ".github/workflows/publish-pypi.yml@main"),
                             ("event", "release"), ("repository", {"full_name": "other/fork"}),
                             ("head_repository", {"full_name": "other/fork"}), ("status", "queued")):
            run, jobs = receipts(); run[field] = value
            with self.subTest(field=field), self.assertRaises(pf.PreflightError): self.review(run, jobs)

    def test_completed_unsuccessful_workflow_not_complete(self):
        run, jobs = receipts(); run.update(status="completed", conclusion="failure")
        info = self.review(run, jobs)
        self.assertEqual(info["reported_completed_verified"], 12)
        self.assertFalse(info["preflight_cells_complete"])
        self.assertFalse(info["workflow_receipt_state_acceptable"])

    def test_cli_exit_status_partial_and_invalid(self):
        run, jobs = receipts()
        jobs["jobs"] = jobs["jobs"][1:]
        jobs["total_count"] -= 1
        args = ["review", "--commit", COMMIT, "--tree", TREE, "--version", VERSION,
                "--production-commit", PUBLIC, "--production-version", PUBLIC_VERSION,
                "--run", "run.json", "--jobs", "jobs.json", "--run-id", str(RUN), "--attempt", str(ATTEMPT)]
        out = io.StringIO()
        with patch.object(pf, "verify_candidate", return_value={}), patch.object(pf, "read_receipt", side_effect=[run, jobs]), contextlib.redirect_stdout(out):
            self.assertEqual(pf.main(args), 1)
        self.assertFalse(json.loads(out.getvalue())["release_authorized"])
        run["event"] = "release"
        with patch.object(pf, "verify_candidate", return_value={}), patch.object(pf, "read_receipt", side_effect=[run, jobs]), contextlib.redirect_stderr(io.StringIO()):
            self.assertEqual(pf.main(args), 2)

    def test_strict_bounded_receipts(self):
        with tempfile.TemporaryDirectory() as name:
            file = Path(name) / "receipt.json"
            for content in (b'{"jobs":[],"jobs":[]}', b'{"n":NaN}', b'{"n":1e999}',
                            b'{"n":' + b'9' * 30 + b'}', b'[]', b'\xff', b'{'):
                file.write_bytes(content)
                with self.subTest(content=content[:30]), self.assertRaises(pf.PreflightError): pf.read_receipt(file)
            file.write_text('{"total_count":0,"jobs":[]}', encoding="utf-8")
            self.assertEqual(pf.read_receipt(file), {"total_count": 0, "jobs": []})
            with patch.object(pf, "MAX_RECEIPT_BYTES", 2), self.assertRaises(pf.PreflightError): pf.read_receipt(file)


class CandidateTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory(); self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        (self.root / "docs").mkdir(); (self.root / "tests").mkdir()
        self.prepare()

    def prepare(self):
        action = f"- uses: shoubhitroy-create/coverwhy@{PUBLIC} # v{PUBLIC_VERSION}\n"
        (self.root / "README.md").write_text(action + f"pip install coverwhy=={PUBLIC_VERSION}\n", encoding="utf-8")
        (self.root / "docs/quickstart.md").write_text(action, encoding="utf-8")
        (self.root / "docs/index.html").write_text(action + f'pip install coverwhy=={PUBLIC_VERSION}\nconst RELEASED_VERSION="{PUBLIC_VERSION}";', encoding="utf-8")
        (self.root / "coverwhy.py").write_text(f'__version__ = "{VERSION}"\n', encoding="utf-8")
        (self.root / "pyproject.toml").write_text(f'[project]\nversion = "{VERSION}"\n[tool.abc]\nfoo = 1\n', encoding="utf-8")
        (self.root / "tests/platform_package_manifest.json").write_text(json.dumps({
            "name": "coverwhy", "version": VERSION, "requires_python": ">=3.9", "requires_dist": [],
            "scripts": pf.SCRIPTS, "files": {"a": "a"}}), encoding="utf-8")

    def verify(self, *, actual_commit=COMMIT, actual_tree=TREE, dirty="", tag_status=1, current_tag=PUBLIC):
        def git(root, *args):
            self.assertEqual(root, self.root)
            if args[0] == "status": return dirty
            if args[-1] == "HEAD^{commit}": return actual_commit
            if args[-1] == "HEAD^{tree}": return actual_tree
            if args[-1] == f"refs/tags/v{PUBLIC_VERSION}^{{commit}}": return current_tag
            raise AssertionError(args)
        with patch.object(pf, "_git", side_effect=git), patch.object(pf, "check_tree_bytes", return_value=5), patch.object(pf.subprocess, "run", return_value=SimpleNamespace(returncode=tag_status)), patch.dict(os.environ, {"GITHUB_SHA": COMMIT}):
            return pf.verify_candidate(self.root, COMMIT, TREE, VERSION, PUBLIC, PUBLIC_VERSION)

    def test_exact_identity_versions_and_public_pins(self):
        out = self.verify()
        self.assertEqual(out["version"], VERSION)
        self.assertEqual(out["tracked_blobs_verified"], 5)
        self.assertEqual(len(out["manifest_sha256"]), 64)
        self.assertFalse(out["release_authorized"])
        for changes in ({"actual_commit": "d" * 40}, {"actual_tree": "d" * 40}, {"dirty": " M README.md"},
                        {"tag_status": 0}, {"tag_status": 128}, {"current_tag": "d" * 40}):
            with self.subTest(changes=changes), self.assertRaises(pf.PreflightError): self.verify(**changes)

    def test_version_manifest_pin_conflicts_fail(self):
        for filename, body in (
            ("coverwhy.py", '__version__ = "0.8.1"\n'),
            ("pyproject.toml", '[project]\nversion="0.8.1"\n'),
            ("tests/platform_package_manifest.json", '{"version":"0.8.1"}'),
            ("README.md", f"pip install coverwhy=={VERSION}\n"),
            ("docs/index.html", f'const RELEASED_VERSION="{VERSION}";'),
            ("docs/quickstart.md", (self.root / "docs/quickstart.md").read_text() + f"- uses: shoubhitroy-create/coverwhy@{COMMIT} # v{VERSION}\n"),
        ):
            self.prepare(); (self.root / filename).write_text(body, encoding="utf-8")
            with self.subTest(filename=filename), self.assertRaises(pf.PreflightError): self.verify()

    def test_mixed_primary_pins_are_rejected_even_with_correct_old_examples_present(self):
        for filename, added in (
            ("README.md", "- uses: shoubhitroy-create/coverwhy@v0.8.0rc1"),
            ("docs/quickstart.md", 'uses: "ShoubhitRoy-create/CoverWhy@' + COMMIT + '"'),
            ("docs/index.html", "<pre>- uses: shoubhitroy-create/coverwhy@main</pre>"),
            ("README.md", "python -m pip install coverwhy==0.8.0rc1"),
            ("docs/index.html", '<pre>pip install --no-deps "coverwhy==0.8.0rc1"</pre>'),
            ("README.md", "pip3 install https://github.com/shoubhitroy-create/coverwhy/archive/refs/tags/v0.8.0rc1.zip"),
            ("docs/quickstart.md", "uvx coverwhy@0.8.0rc1 base.out head.out"),
            ("README.md", "pipx run --spec coverwhy==0.8.0rc1 coverwhy --help"),
        ):
            self.prepare()
            file = self.root / filename
            file.write_text(file.read_text(encoding="utf-8") + "\n" + added + "\n", encoding="utf-8")
            with self.subTest(filename=filename, snippet=added), self.assertRaises(pf.PreflightError):
                self.verify()

    def test_deliberately_labeled_preview_example_and_historical_prose_are_not_production(self):
        file = self.root / "README.md"
        prior = file.read_text(encoding="utf-8")
        historical = "\nOld case study used `coverwhy==0.6.1`.\n"
        preview = (f"\n{pf._PREVIEW_BEGIN}\n**{pf._PREVIEW_LABEL}**\n"
                   "```sh\npip install --index-url https://test.pypi.org/simple coverwhy==0.8.0rc1\n```\n"
                   "- uses: shoubhitroy-create/coverwhy@v0.8.0rc1\n"
                   f"{pf._PREVIEW_END}\n")
        file.write_text(prior + historical + preview, encoding="utf-8")
        self.assertFalse(self.verify()["release_authorized"])
        for bad in (preview.replace(pf._PREVIEW_LABEL, "New production recommendation"),
                    preview.replace(f"**{pf._PREVIEW_LABEL}**", f"<!-- {pf._PREVIEW_LABEL} -->"),
                    preview.replace(f"**{pf._PREVIEW_LABEL}**", f"Do not show the label {pf._PREVIEW_LABEL}"),
                    preview.replace(pf._PREVIEW_END, ""),
                    preview.replace(pf._PREVIEW_END, pf._PREVIEW_BEGIN)):
            file.write_text(prior + bad, encoding="utf-8")
            with self.subTest(bad=bad[:100]), self.assertRaises(pf.PreflightError): self.verify()
        file.write_text(prior + preview.replace(f"**{pf._PREVIEW_LABEL}**", f"<p><strong>{pf._PREVIEW_LABEL}</strong></p>"), encoding="utf-8")
        self.assertFalse(self.verify()["release_authorized"])
        # Moving the only official examples into the exempt preview is not a
        # way to satisfy the primary production-pin presence requirement.
        file.write_text(f"{pf._PREVIEW_BEGIN}\n{pf._PREVIEW_LABEL}\n{prior}\n{pf._PREVIEW_END}\n", encoding="utf-8")
        with self.assertRaises(pf.PreflightError): self.verify()

    def test_raw_blob_bytes_detect_checkout_line_ending_normalization(self):
        canonical = b"example\n"
        file = self.root / "tracked.txt"
        file.write_bytes(canonical)
        digest = hashlib.sha1(f"blob {len(canonical)}\0".encode() + canonical, usedforsecurity=False).hexdigest()
        listing = f"100644 blob {digest}\ttracked.txt\0".encode()
        with patch.object(pf.subprocess, "run", return_value=SimpleNamespace(returncode=0, stdout=listing)):
            self.assertEqual(pf.check_tree_bytes(self.root), 1)
            file.write_bytes(b"example\r\n")
            with self.assertRaisesRegex(pf.PreflightError, "exact Git blob"):
                pf.check_tree_bytes(self.root)
        with patch.object(pf.subprocess, "run", return_value=SimpleNamespace(returncode=0, stdout=listing.replace(b"100644", b"120000"))):
            with self.assertRaises(pf.PreflightError): pf.check_tree_bytes(self.root)

    def test_native_architecture_and_rosetta_checks(self):
        for cell, system, machine, version in [("mac-intel-py12", "Darwin", "x86_64", 12),
                                               ("mac-arm-py12", "Darwin", "arm64", 12),
                                               ("windows-py13", "Windows", "AMD64", 13)]:
            with self.subTest(cell=cell), patch.object(pf.platform, "system", return_value=system), \
                    patch.object(pf.platform, "machine", return_value=machine), \
                    patch.object(pf.sys, "version_info", SimpleNamespace(major=3, minor=version)), \
                    patch.object(pf.platform, "python_version", return_value=f"3.{version}.0"), \
                    patch.object(pf.os, "uname", return_value=SimpleNamespace(machine=machine), create=True), \
                    patch.object(pf.subprocess, "run", return_value=SimpleNamespace(returncode=0, stdout="")):
                self.assertEqual(pf.check_host(cell)["cell"], cell)
                with patch.object(pf.platform, "machine", return_value="wrong"), self.assertRaises(pf.PreflightError): pf.check_host(cell)
                if system == "Darwin":
                    with patch.object(pf.subprocess, "run", return_value=SimpleNamespace(returncode=0, stdout="1\n")), self.assertRaises(pf.PreflightError): pf.check_host(cell)

    def test_offline_env_and_workflow_readonly_contract(self):
        with patch.dict(os.environ, {"PIP_INDEX_URL": "https://private.invalid", "PYTHONPATH": "private"}):
            env = pf._offline_env()
        self.assertEqual(env["PIP_NO_INDEX"], "1")
        self.assertNotIn("PIP_INDEX_URL", env)
        self.assertNotIn("PYTHONPATH", env)
        config = (pf.ROOT / pf.WORKFLOW_PATH).read_text(encoding="utf-8")
        import re
        cells = re.findall(r"\{cell: ([^,]+), runner: ([^,]+), python: '([^']+)'\}", config)
        self.assertEqual(set(pf.CELLS), {cell for cell, _, _ in cells})
        self.assertEqual(len(cells), len(pf.CELLS))
        for cell, runner, version in cells:
            os_name, arch, expected = pf.CELLS[cell]
            self.assertEqual(version, expected)
            if os_name == "Darwin": self.assertEqual(runner, "macos-15" if arch == "arm64" else "macos-15-intel")
        for step in pf.STEPS: self.assertIn("name: " + step, config)
        self.assertNotRegex(config, r"(?:contents|actions|id-token|packages):\s*write")
        self.assertNotIn("uses: actions/upload-artifact", config)
        self.assertNotRegex(config, r"(?m)^\s+(?:push|release|pull_request):")
        self.assertIn("workflow_dispatch:", config)


if __name__ == "__main__":
    unittest.main()
