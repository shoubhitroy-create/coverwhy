"""Controlled verification of exact upload artifacts; no tag or publication."""
from __future__ import annotations

import base64
import contextlib
import csv
import hashlib
import importlib.util
import io
import json
import os
import tarfile
import tempfile
import unittest
import zipfile
from pathlib import Path
from unittest.mock import patch

import release_upload_verify as gate

VERSION = "0.8.0rc1"
COMMIT = "a" * 40
TREE = "b" * 40
TAG = "refs/tags/v" + VERSION
BRANCH = "refs/heads/qa/reviewed"
WHEEL, SDIST = gate.artifact_names(VERSION)
DISTINFO = "coverwhy-" + VERSION + ".dist-info/"
METADATA = (
    f"Metadata-Version: 2.4\nName: coverwhy\nVersion: {VERSION}\n"
    "Requires-Python: >=3.9\nLicense-Expression: MIT\nLicense-File: LICENSE\n"
    "Project-URL: Homepage, https://example.com/project/\n"
    "Project-URL: Repository, https://example.com/repository/\n"
    "Author: Test Author\nDescription-Content-Type: text/markdown\n\n"
    "# CoverWhy\n"
).encode()
ENTRIES = ("[console_scripts]\n" + "".join(f"{name} = {entry}\n" for name, entry in sorted(gate.SCRIPTS.items()))).encode()
WHEEL_HEADERS = b"Wheel-Version: 1.0\nRoot-Is-Purelib: true\nTag: py3-none-any\n"
TOP = b"coverwhy\n"
SPEC = importlib.util.spec_from_file_location("actual_wheel_verifier", gate.ROOT / "tests/verify_platform_wheel.py")
assert SPEC is not None and SPEC.loader is not None
wheel_verifier = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(wheel_verifier)


class Fixture(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name) / "source"; self.root.mkdir()
        self.dist = Path(self.temp.name) / "dist"; self.dist.mkdir()
        self.manifest = {"name": "coverwhy", "version": VERSION, "requires_python": ">=3.9",
                         "requires_dist": [], "scripts": gate.SCRIPTS,
                         "files": {"coverwhy.py": "coverwhy.py"}}
        for name in gate.SDIST_SOURCE_EXTRAS | {"coverwhy.py", "tests/platform_package_manifest.json"}:
            path = self.root / name
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(b"reviewed source\n")
        (self.root / "coverwhy.py").write_text(f'__version__ = "{VERSION}"\n', encoding="utf-8")
        (self.root / "pyproject.toml").write_text(
            f'[project]\nname = "coverwhy"\nversion = "{VERSION}"\n'
            'requires-python = ">=3.9"\nlicense = "MIT"\n\n'
            '[project.urls]\nHomepage = "https://example.com/project/"\n'
            'Repository = "https://example.com/repository/"\n', encoding="utf-8")
        (self.root / "PACKAGE.md").write_bytes(b"# CoverWhy\n")
        (self.root / "tests/platform_package_manifest.json").write_text(json.dumps(self.manifest), encoding="utf-8")
        self.wheel_files = {"coverwhy.py": (self.root / "coverwhy.py").read_bytes(),
                            DISTINFO + "METADATA": METADATA, DISTINFO + "entry_points.txt": ENTRIES,
                            DISTINFO + "top_level.txt": TOP, DISTINFO + "WHEEL": WHEEL_HEADERS,
                            DISTINFO + "licenses/LICENSE": (self.root / "LICENSE").read_bytes()}
        self.sdist_files = {name: (self.root / name).read_bytes()
                            for name in gate.SDIST_SOURCE_EXTRAS | {"coverwhy.py"}}
        self.sdist_files.update({"PKG-INFO": METADATA, gate.EGG + "PKG-INFO": METADATA,
                                 gate.EGG + "entry_points.txt": ENTRIES, gate.EGG + "top_level.txt": TOP,
                                 gate.EGG + "dependency_links.txt": b"\n",
                                 "setup.cfg": b"[egg_info]\ntag_build = \ntag_date = 0\n\n"})
        self.sdist_files[gate.EGG + "SOURCES.txt"] = ("\n".join(sorted(
            (set(self.sdist_files) | {gate.EGG + "SOURCES.txt"}) - {"PKG-INFO", "setup.cfg"})) + "\n").encode()

    def wheel(self, edits=None, bad_record=False):
        files = dict(self.wheel_files)
        if edits is not None: edits(files)
        record = io.StringIO()
        writer = csv.writer(record)
        for name, data in files.items():
            digest = base64.urlsafe_b64encode(hashlib.sha256(data).digest()).decode().rstrip("=")
            writer.writerow([name, "sha256=" + ("wrong" if bad_record else digest), len(data)])
        writer.writerow([DISTINFO + "RECORD", "", ""])
        files[DISTINFO + "RECORD"] = record.getvalue().encode()
        with zipfile.ZipFile(self.dist / WHEEL, "w", zipfile.ZIP_DEFLATED) as archive:
            for name, data in files.items(): archive.writestr(name, data)
        return (self.dist / WHEEL).read_bytes()

    def sdist(self, edits=None, extra_link=False, duplicate=False):
        files = dict(self.sdist_files)
        if edits is not None: edits(files)
        with tarfile.open(self.dist / SDIST, "w:gz") as archive:
            for name, data in files.items():
                item = tarfile.TarInfo(f"coverwhy-{VERSION}/{name}")
                item.size = len(data)
                archive.addfile(item, io.BytesIO(data))
            if extra_link:
                link = tarfile.TarInfo(f"coverwhy-{VERSION}/extra.py")
                link.type = tarfile.SYMTYPE; link.linkname = "coverwhy.py"
                archive.addfile(link)
            if duplicate:
                item = tarfile.TarInfo(f"coverwhy-{VERSION}/coverwhy.py")
                archive.addfile(item, io.BytesIO(b""))
        return (self.dist / SDIST).read_bytes()

    def metadata(self, wheel=None):
        return gate._wheel_generated(self.wheel() if wheel is None else wheel, VERSION, self.root, self.manifest)

    def test_exact_inventory_matches_independent_wheel_verifier_and_sdist(self):
        meta = self.metadata()
        with patch.object(wheel_verifier, "ROOT", self.root):
            self.assertEqual(wheel_verifier.verify(self.dist / WHEEL)["version"], VERSION)
        self.assertEqual(gate.verify_sdist(self.sdist(), VERSION, self.root, self.manifest, meta),
                         len(gate.SDIST_SOURCE_EXTRAS) + 1)
        self.assertEqual(set(gate.read_dist(self.dist, VERSION)), {WHEEL, SDIST})

    def test_history_entrypoint_is_required_by_both_reviewed_inventories(self):
        # Literal checks prevent a dropped command in both inventories from
        # silently making the controlled wheel fixture accept the omission.
        reviewed = wheel_verifier.load_manifest()
        self.assertEqual(reviewed["scripts"], gate.SCRIPTS)
        self.assertEqual(reviewed["scripts"]["coverwhy-history"], "coverwhy_history:main")
        self.assertEqual(reviewed["files"]["coverwhy_history.py"], "coverwhy_history.py")

    def test_rehashed_missing_or_rebound_history_entrypoint_rejected(self):
        entry = b"coverwhy-history = coverwhy_history:main\n"
        self.assertIn(entry, ENTRIES)
        for replacement in (b"", b"coverwhy-history = coverwhy:main\n"):
            self.wheel(lambda files: files.update({DISTINFO + "entry_points.txt": ENTRIES.replace(entry, replacement)}))
            with (self.subTest(replacement=replacement), patch.object(wheel_verifier, "ROOT", self.root),
                  self.assertRaisesRegex(ValueError, "Unexpected installed console scripts")):
                wheel_verifier.verify(self.dist / WHEEL)

    def test_gcov_entrypoint_is_required_by_both_reviewed_inventories(self):
        reviewed = wheel_verifier.load_manifest()
        self.assertEqual(reviewed["scripts"], gate.SCRIPTS)
        self.assertEqual(reviewed["scripts"]["coverwhy-gcov"], "coverwhy_gcov:main")
        self.assertEqual(reviewed["files"]["coverwhy_gcov.py"], "coverwhy_gcov.py")

    def test_rehashed_missing_or_rebound_gcov_entrypoint_rejected(self):
        entry = b"coverwhy-gcov = coverwhy_gcov:main\n"
        self.assertIn(entry, ENTRIES)
        for replacement in (b"", b"coverwhy-gcov = coverwhy:main\n"):
            self.wheel(lambda files: files.update({DISTINFO + "entry_points.txt": ENTRIES.replace(entry, replacement)}))
            with (self.subTest(replacement=replacement), patch.object(wheel_verifier, "ROOT", self.root),
                  self.assertRaisesRegex(ValueError, "Unexpected installed console scripts")):
                wheel_verifier.verify(self.dist / WHEEL)

    def test_rehashed_wrong_module_extra_missing_and_record(self):
        for edit, bad_record in (
            (lambda f: f.update({"coverwhy.py": b"substituted code"}), False),
            (lambda f: f.update({"extra_package/__init__.py": b"extra"}), False),
            (lambda f: f.pop("coverwhy.py"), False), (None, True),
        ):
            self.wheel(edit, bad_record)
            with self.subTest(bad_record=bad_record, edit=edit), patch.object(wheel_verifier, "ROOT", self.root), self.assertRaises(ValueError):
                wheel_verifier.verify(self.dist / WHEEL)

    def test_wrong_or_duplicate_identity_metadata_and_wheel_tag(self):
        for body in (METADATA.replace(VERSION.encode(), b"0.7.1"),
                     METADATA.replace(b"Name: coverwhy", b"Name: impostor"),
                     METADATA.replace(b"Requires-Python: >=3.9", b"Requires-Python: >=3.14"),
                     METADATA.replace(b"Name: coverwhy", b"Name: coverwhy\nName: impostor"),
                     METADATA.replace(b"Name: coverwhy", b"Name: coverwhy\nRequires-Dist: extra"),
                     METADATA.replace(b"# CoverWhy", b"# Wrong description")):
            with self.subTest(body=body[:80]), self.assertRaises(gate.PreflightError):
                self.metadata(self.wheel(lambda f, body=body: f.update({DISTINFO + "METADATA": body})))
        with self.assertRaises(gate.PreflightError):
            self.metadata(self.wheel(lambda f: f.update({DISTINFO + "WHEEL": WHEEL_HEADERS + b"Root-Is-Purelib: false\n"})))

    def test_consistently_forged_public_metadata_and_recomputed_record_rejected(self):
        # This reproduced against the old gate: all runtime/build sources
        # remain unchanged; the wheel RECORD is recomputed and both sdist
        # copies of PKG-INFO agree with the altered direct wheel.
        forged = METADATA.replace(b"License-Expression: MIT", b"License-Expression: Apache-2.0").replace(
            b"Homepage, https://example.com/project/", b"Homepage, https://example.invalid/project/")
        self.wheel(lambda f: f.update({DISTINFO + "METADATA": forged}))
        candidate = self.sdist(lambda f: f.update({"PKG-INFO": forged, gate.EGG + "PKG-INFO": forged}))
        with patch.object(wheel_verifier, "ROOT", self.root):
            # Independent existing inventory/RECORD verification agrees;
            # the source metadata binding must be stricter.
            self.assertEqual(wheel_verifier.verify(self.dist / WHEEL)["version"], VERSION)
        self.assertEqual(gate.verify_sdist(candidate, VERSION, self.root, self.manifest,
                         {"METADATA": forged, "entry_points.txt": ENTRIES, "top_level.txt": TOP}),
                         len(gate.SDIST_SOURCE_EXTRAS) + 1)
        with patch.object(gate, "verified_checkout", return_value={}), patch.object(gate, "_command") as command:
            with self.assertRaisesRegex(gate.PreflightError, "reviewed project metadata"):
                gate.verify_upload(self.root, self.dist, COMMIT, TREE, VERSION, BRANCH, "testpypi")
            command.assert_not_called()

    def test_metadata_not_explicitly_listed_must_match_authoritative_rebuilt_wheel(self):
        canonical = self.wheel()
        forged = METADATA.replace(b"Author: Test Author", b"Author: Other Author")
        self.wheel(lambda f: f.update({DISTINFO + "METADATA": forged}))
        self.sdist(lambda f: f.update({"PKG-INFO": forged, gate.EGG + "PKG-INFO": forged}))

        def run(args, _cwd, **_kwargs):
            if "--wheel-dir" in args:
                directory = Path(args[args.index("--wheel-dir") + 1])
                directory.mkdir(parents=True)
                (directory / WHEEL).write_bytes(canonical)
            return ""

        with patch.object(gate, "verified_checkout", return_value={}), patch.object(
                gate, "_command", side_effect=run), patch.object(gate, "_installed_smoke") as installed:
            with self.assertRaisesRegex(gate.PreflightError, "rebuilt from reviewed sdist sources"):
                gate.verify_upload(self.root, self.dist, COMMIT, TREE, VERSION, BRANCH, "testpypi")
            installed.assert_not_called()

    def test_ambiguous_or_conflicting_public_metadata_rejected(self):
        for extra in (b"License-Expression: Apache-2.0", b"Home-page: https://example.invalid/",
                      b"License: Apache-2.0", b"Project-URL: Homepage, https://example.invalid/"):
            forged = METADATA.replace(b"Author: Test Author", b"Author: Test Author\n" + extra)
            with self.subTest(extra=extra), self.assertRaises(gate.PreflightError):
                self.metadata(self.wheel(lambda f, forged=forged: f.update({DISTINFO + "METADATA": forged})))
        project = self.root / "pyproject.toml"
        initial = project.read_text(encoding="utf-8")
        for text in (initial.replace('license = "MIT"', 'license = "MIT"\nlicense = "Apache-2.0"'),
                     initial + 'homepage = "https://example.invalid/"\n'):
            project.write_text(text, encoding="utf-8")
            with self.assertRaises(gate.PreflightError):
                self.metadata()

    def test_sdist_source_extra_missing_generated_hook_symlink_and_duplicate_rejected(self):
        meta = self.metadata()
        changes = (
            lambda f: f.update({"coverwhy.py": b"substitution"}),
            lambda f: f.pop("coverwhy.py"),
            lambda f: f.update({"extra.py": b"unexpected"}),
            lambda f: f.update({"pyproject.toml": b"[build-system]\nbuild-backend='malicious'"}),
            lambda f: f.update({"setup.cfg": b"[egg_info]\ntag_build=\ntag_date=0\n[build]\nbuild_base=other\n"}),
            lambda f: f.update({gate.EGG + "SOURCES.txt": b"../outside.py\n"}),
            lambda f: f.update({"PKG-INFO": METADATA.replace(VERSION.encode(), b"0.7.1")}),
            lambda f: f.update({"../escape.py": b"unexpected"}),
        )
        for edit in changes:
            with self.subTest(edit=edit), self.assertRaises(gate.PreflightError):
                gate.verify_sdist(self.sdist(edit), VERSION, self.root, self.manifest, meta)
        for mode in ("extra_link", "duplicate"):
            with self.subTest(mode=mode), self.assertRaises(gate.PreflightError):
                gate.verify_sdist(self.sdist(**{mode: True}), VERSION, self.root, self.manifest, meta)

    def test_bounded_archives_and_distribution_directory(self):
        meta = self.metadata()
        candidate = self.sdist()
        with patch.object(gate, "MAX_EXPANDED", 10), self.assertRaises(gate.PreflightError):
            gate.verify_sdist(candidate, VERSION, self.root, self.manifest, meta)
        with patch.object(gate, "MAX_MEMBERS", 2), self.assertRaises(gate.PreflightError):
            self.metadata()
        with patch.object(gate, "MAX_ARTIFACT", 10), self.assertRaises(gate.PreflightError):
            gate.read_dist(self.dist, VERSION)
        (self.dist / "extra.whl").write_bytes(b"not planned")
        with self.assertRaises(gate.PreflightError): gate.read_dist(self.dist, VERSION)
        (self.dist / "extra.whl").unlink()
        (self.dist / SDIST).unlink()
        with self.assertRaises(gate.PreflightError): gate.read_dist(self.dist, VERSION)
        (self.dist / SDIST).mkdir()
        with self.assertRaises(gate.PreflightError): gate.read_dist(self.dist, VERSION)

    def test_exact_download_digest_receipt_does_not_authorize(self):
        self.wheel(); self.sdist()
        receipt = {"schema": gate.RECEIPT_SCHEMA, "candidate_commit": COMMIT, "candidate_tree": TREE,
                   "version": VERSION, "ref": BRANCH, "target": "testpypi",
                   "release_authorized": False, "offline_installed_smoke": True,
                   "artifacts": gate.fingerprints(gate.read_dist(self.dist, VERSION))}
        args = (VERSION, COMMIT, TREE, BRANCH, "testpypi")
        gate.verify_download(self.dist, receipt, *args)
        for key, value in (("candidate_tree", "c" * 40), ("offline_installed_smoke", False),
                           ("release_authorized", True), ("target", "pypi"), ("ref", TAG)):
            with self.subTest(key=key), self.assertRaises(gate.PreflightError):
                gate.verify_download(self.dist, {**receipt, key: value}, *args)
        with self.assertRaises(gate.PreflightError):
            gate.verify_download(self.dist, {**receipt, "target": "pypi"}, VERSION, COMMIT, TREE, BRANCH, "pypi")
        for name in (WHEEL, SDIST):
            original = (self.dist / name).read_bytes()
            substitute = bytes([original[0] ^ 1]) + original[1:]
            (self.dist / name).write_bytes(substitute)
            with self.subTest(name=name), self.assertRaises(gate.PreflightError):
                gate.verify_download(self.dist, receipt, *args)
            (self.dist / name).write_bytes(original)

    def test_tag_target_checkout_and_event_explicit(self):
        def git(_root, *args):
            if args == ("rev-parse", "--verify", "HEAD^{commit}"): return COMMIT
            if args == ("rev-parse", "HEAD^{tree}"): return TREE
            if args[0] in ("status", "check-ref-format"): return ""
            if args[-1] in (TAG + "^{commit}", BRANCH + "^{commit}"): return COMMIT
            raise AssertionError(args)
        with patch.object(gate, "_git", side_effect=git), patch.object(gate, "check_tree_bytes", return_value=10), patch.dict(os.environ, {}, clear=True):
            for ref, target in ((TAG, "pypi"), (TAG, "testpypi"), (BRANCH, "testpypi")):
                result = gate.verified_checkout(self.root, COMMIT, TREE, VERSION, ref, target)
                self.assertEqual((result["ref"], result["target"]), (ref, target))
            for ref, target in ((BRANCH, "pypi"), ("refs/tags/v0.7.1", "pypi"),
                                ("refs/tags/v0.7.1", "testpypi"), ("HEAD", "testpypi")):
                with self.subTest(ref=ref, target=target), self.assertRaises(gate.PreflightError):
                    gate.verified_checkout(self.root, COMMIT, TREE, VERSION, ref, target)
            with self.assertRaises(gate.PreflightError):
                gate.verified_checkout(self.root, COMMIT, "d" * 40, VERSION, TAG, "pypi")
            with patch.dict(os.environ, {"GITHUB_SHA": "d" * 40}), self.assertRaises(gate.PreflightError):
                gate.verified_checkout(self.root, COMMIT, TREE, VERSION, TAG, "pypi")
            with patch.dict(os.environ, {"GITHUB_REF": BRANCH}), self.assertRaises(gate.PreflightError):
                gate.verified_checkout(self.root, COMMIT, TREE, VERSION, TAG, "pypi")
        def wrong_tag(root, *args):
            return "d" * 40 if args == ("rev-parse", "--verify", TAG + "^{commit}") else git(root, *args)
        with patch.object(gate, "_git", side_effect=wrong_tag), patch.dict(os.environ, {}, clear=True), self.assertRaises(gate.PreflightError):
            gate.verified_checkout(self.root, COMMIT, TREE, VERSION, TAG, "pypi")

    def test_cli_rejects_unverified_tag_before_archive_or_build(self):
        args = ["verify", "--dist", str(self.dist), "--version", VERSION,
                "--commit", COMMIT, "--tree", TREE, "--ref", BRANCH, "--target", "pypi"]
        with patch.object(gate, "read_dist") as read, patch.object(gate, "_command") as command:
            with contextlib.redirect_stderr(io.StringIO()):
                self.assertEqual(gate.main(args), 2)
            read.assert_not_called(); command.assert_not_called()

    def test_bad_sdist_cannot_reach_build_or_install(self):
        self.wheel(); self.sdist(lambda f: f.update({"setup.cfg": b"[build]\nbuild_base=wrong"}))
        with patch.object(gate, "verified_checkout", return_value={}), patch.object(gate, "_command") as command:
            with self.assertRaises(gate.PreflightError):
                gate.verify_upload(self.root, self.dist, COMMIT, TREE, VERSION, BRANCH, "testpypi")
            self.assertEqual(command.call_count, 1)
            self.assertIn("verify_platform_wheel.py", " ".join(command.call_args.args[0]))


if __name__ == "__main__":
    unittest.main()
