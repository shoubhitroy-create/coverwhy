"""Local synthetic archive/adversarial checks plus native producer fixtures."""
import base64
import csv
import gzip
import errno
import hashlib
import io
import json
import os
from pathlib import Path
import stat
import struct
import subprocess
import sys
import tarfile
import tempfile
import unittest
import warnings
import zipfile
from unittest.mock import Mock, patch

import coverwhy_package_artifacts as pa


DIST = "fixture-1.0.dist-info/"


def zip_bytes(items, *, mode=zipfile.ZIP_DEFLATED, comment=b"", time=(2026, 1, 1, 0, 0, 0)):
    buffer = io.BytesIO()
    with warnings.catch_warnings():
        warnings.simplefilter("ignore", UserWarning)
        with zipfile.ZipFile(buffer, "w") as archive:
            archive.comment = comment
            for name, data in items:
                info = name if isinstance(name, zipfile.ZipInfo) else zipfile.ZipInfo(name, date_time=time)
                archive.writestr(info, data, compress_type=mode)
    return buffer.getvalue()


def wheel(files=None, *, python=">=3.9", dependency="fixture-dep>=1", entry="fixture:main", record=True):
    files = dict(files or {"fixture.py": b"def main(): pass\n"})
    files[DIST+"METADATA"] = (f"Metadata-Version: 2.4\nName: fixture\nVersion: 1.0\nRequires-Python: {python}\n"
                              f"Requires-Dist: {dependency}\n\n").encode()
    files[DIST+"WHEEL"] = b"Wheel-Version: 1.0\nRoot-Is-Purelib: true\nTag: py3-none-any\n\n"
    files[DIST+"entry_points.txt"] = f"[console_scripts]\nfixture = {entry}\n".encode()
    if record:
        stream = io.StringIO(newline="")
        writer = csv.writer(stream)
        for path, data in files.items():
            checksum = base64.urlsafe_b64encode(hashlib.sha256(data).digest()).decode().rstrip("=")
            writer.writerow([path, "sha256="+checksum, len(data)])
        writer.writerow([DIST+"RECORD", "", ""])
        files[DIST+"RECORD"] = stream.getvalue().encode()
    return files


def tar_bytes(files, *, compressed=True, fmt=tarfile.USTAR_FORMAT):
    buffer = io.BytesIO()
    with tarfile.open(fileobj=buffer, mode="w", format=fmt) as archive:
        for name, payload in files:
            if isinstance(name, tarfile.TarInfo):
                info = name
            else:
                info = tarfile.TarInfo(name)
                info.size = len(payload)
            archive.addfile(info, io.BytesIO(payload))
    return gzip.compress(buffer.getvalue()) if compressed else buffer.getvalue()


def npm(files=None, **fields):
    obj = {"name": "fixture", "version": "1.0.0", "main": "index.js", **fields}
    return [("package/package.json", json.dumps(obj).encode()), *list(files or [("package/index.js", b"hello")])]


class PackageArtifactTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.path = Path(tmp.name, "first")
        self.head = Path(tmp.name, "second")

    def read(self, data, path=None):
        target = path or self.path
        target.write_bytes(data)
        return pa.read_artifact(str(target))

    def compare(self, left, right, private=False):
        return pa.compare_artifacts(self.read(left), self.read(right, self.head), private=private)

    def command(self, mode, before, after=None, *options):
        self.path.write_bytes(before)
        args = [sys.executable, "-m", "coverwhy_package_artifacts", mode, str(self.path)]
        if after is not None:
            self.head.write_bytes(after)
            args.append(str(self.head))
        return subprocess.run(args + list(options), check=False, capture_output=True)

    def test_wheel_record_and_metadata_native_style(self):
        artifact = self.read(zip_bytes(list(wheel().items())))
        self.assertEqual(artifact.record_check["status"], "matched_nonself_members")
        self.assertEqual(artifact.record_check["verified_nonself_files"], 4)
        self.assertEqual(artifact.checklist["essential_metadata_files"], {"METADATA": True, "WHEEL": True, "RECORD": True})

    def test_exact_member_comparison_add_remove_change(self):
        a = zip_bytes(list(wheel({"a.py": b"one", "b.py": b"old"}).items()))
        b = zip_bytes(list(wheel({"a.py": b"two", "c.py": b"new"}).items()))
        result = self.compare(a, b)
        self.assertEqual(result["counts"], {"added": 1, "removed": 1, "content_changed": 2,
                                             "same_bytes": 3, "content_withheld": 0})
        self.assertEqual(result["representation"], "member_inventory_or_bytes_changed")
        self.assertNotIn("a.py", json.dumps(result))

    def test_scope_category_drift_explicit(self):
        before = zip_bytes([("source.py", b"x"), ("test/test_x.py", b"y")])
        after = zip_bytes([("source.py", b"x"), ("docs/readme.md", b"z"), ("native.node", b"q")])
        result = self.compare(before, after)
        self.assertEqual(result["file_category_count_deltas"],
                         {"documentation": 1, "native_binary": 1, "test_files": -1})

    def test_identical_member_bytes_vs_archive_metadata(self):
        files = list(wheel().items())
        a = zip_bytes(files, mode=zipfile.ZIP_DEFLATED)
        b = zip_bytes(list(reversed(files)), mode=zipfile.ZIP_STORED, comment=b"other", time=(2026, 2, 1, 0, 0, 0))
        result = self.compare(a, b)
        self.assertEqual(result["representation"], "same_file_member_bytes_different_archive_representation")
        self.assertEqual(result["counts"]["same_bytes"], len(files))
        self.assertFalse(result["archive_bytes_equal"])
        self.assertGreater(result["recorded_file_metadata_changes"], 0)
        self.assertEqual(self.compare(a, a)["representation"], "identical_archive_bytes")

    def test_tar_same_bytes_different_container_gzip(self):
        payload = tar_bytes(npm(), compressed=False)
        result = self.compare(gzip.compress(payload, mtime=1), gzip.compress(payload, mtime=2))
        self.assertEqual(result["representation"], "same_file_member_bytes_different_archive_representation")

    def test_expected_inventory_exact_match_mismatch_and_missing(self):
        payload = zip_bytes(list(wheel().items()))
        artifact = self.read(payload)
        inventory = {"schema_version": 1, "members": [
            {"path": path, "size": member.size, "sha256": member.digest}
            for path, member in artifact.members.items()]}
        check = pa.verify_inventory(artifact, inventory)
        self.assertEqual(check["status"], "exact_observed_match")
        inventory["members"][0]["sha256"] = "0"*64
        failed = pa.verify_inventory(artifact, inventory)
        self.assertEqual(failed["mismatched_files"], 1)
        self.assertEqual(failed["findings"][0]["inventory_record"], 1)
        self.assertIsNotNone(failed["findings"][0]["archive_record"])
        inventory["members"].pop(0)
        check = pa.verify_inventory(artifact, inventory)
        self.assertEqual(check["status"], "mismatch")
        self.assertEqual(check["unexpected_files"], 1)

    def test_inventory_malformed_or_partial_not_claimed_complete(self):
        artifact = self.read(zip_bytes(list(wheel().items())))
        for inventory in (
            {"schema_version": 1, "members": [], "partial": True},
            {"schema_version": 1, "members": [{"path": "../x", "size": 0, "sha256": "0"*64}]},
            {"schema_version": 1, "members": [{"path": "x/", "size": 0, "sha256": "0"*64}]},
            {"schema_version": 1, "members": [{"path": "x", "size": True, "sha256": "0"*64}]},
            {"schema_version": 1, "members": [{"path": "x", "size": 1, "sha256": "0"*63}]},
        ):
            with self.subTest(inventory=inventory), self.assertRaises(pa.ArtifactInputError):
                pa.verify_inventory(artifact, inventory)

    def test_wheel_record_missing_unlisted_mismatch(self):
        files = wheel()
        files["fixture.py"] = b"changed without record update"
        files["unexpected"] = b"new"
        record = self.read(zip_bytes(list(files.items()))).record_check
        self.assertEqual(record["status"], "mismatch")
        self.assertEqual(record["mismatched_files"], 1)
        self.assertEqual(record["unlisted_archive_files"], 1)
        del files["fixture.py"]
        record = self.read(zip_bytes(list(files.items()))).record_check
        self.assertEqual(record["missing_declared_files"], 1)

    def test_exempt_signature_files_are_neither_a_mismatch_nor_verified(self):
        files = wheel()
        files[DIST+"RECORD.jws"] = b"{}"
        files[DIST+"RECORD.p7s"] = b"signature"
        record = self.read(zip_bytes(list(files.items()))).record_check
        self.assertEqual((record["status"], record["unlisted_archive_files"], record["mismatched_files"]),
                         ("inconclusive", 0, 0))
        self.assertEqual((record["verified_nonself_files"], record["unverified_signature_files"]), (4, 2))
        self.assertEqual({f["status"] for f in record["findings"]}, {"signature_file_not_verified"})
        # The exemption covers only the exact neighbours of RECORD and hides no other problem.
        for path in ("RECORD.jws", "other/RECORD.jws", DIST+"sub/RECORD.p7s", DIST+"record.JWS", DIST+"METADATA.jws"):
            with self.subTest(path=path):
                record = self.read(zip_bytes([*wheel().items(), (path, b"{}")])).record_check
                self.assertEqual((record["status"], record["unlisted_archive_files"]), ("mismatch", 1))
        files["fixture.py"] = b"tampered"
        record = self.read(zip_bytes(list(files.items()))).record_check
        self.assertEqual((record["status"], record["mismatched_files"]), ("mismatch", 1))

    def test_record_other_algorithm_inconclusive(self):
        files = wheel()
        files[DIST+"RECORD"] = files[DIST+"RECORD"].replace(b"sha256=", b"sha512=", 1)
        record = self.read(zip_bytes(list(files.items()))).record_check
        self.assertEqual(record["status"], "inconclusive")
        self.assertEqual(record["unsupported_hash_rows"], 1)

    def test_wheel_compatibility_metadata_changes(self):
        a = zip_bytes(list(wheel(python=">=3.9", dependency="dep>=1", entry="fixture:main").items()))
        b = zip_bytes(list(wheel(python=">=3.11", dependency="dep>=2", entry="fixture:run").items()))
        metadata = self.compare(a, b)["compatibility_metadata_changes"]
        self.assertEqual(metadata["requires_python"], "recorded_text_changed")
        self.assertEqual(metadata["requires_dist_records_added"], 1)
        self.assertEqual(metadata["requires_dist_records_removed"], 1)
        self.assertEqual(metadata["entry_point_declarations"]["changed"], 1)

    def test_npm_compatibility_and_missing_literal_targets(self):
        a = tar_bytes(npm(engines={"node": ">=18"}, dependencies={"dep": "^1"}, scripts={"prepare": "SECRET_COMMAND"}))
        b = tar_bytes(npm(engines={"node": ">=20"}, dependencies={"dep": "^2"}, main="missing.js",
                          bin={"cli":"missing-cli.js"}, scripts={"install": "OTHER_SECRET"}))
        result = self.compare(a, b)
        meta = result["compatibility_metadata_changes"]
        self.assertEqual(meta["declarations"]["engines"]["changed"], 1)
        self.assertEqual(meta["declarations"]["dependencies"]["changed"], 1)
        self.assertEqual(meta["declarations"]["scripts"]["added"], 1)
        self.assertEqual(meta["declarations"]["scripts"]["removed"], 1)
        self.assertEqual(meta["candidate_lifecycle_scripts_declared"], ["install"])
        self.assertEqual(result["candidate"]["package_metadata_checklist"]["declared_literal_targets"]["main"], "literal_target_not_found")
        self.assertEqual(result["candidate"]["package_metadata_checklist"]["declared_literal_targets"]["bin"], {"literal_target_not_found": 1})
        self.assertNotIn("SECRET", json.dumps(result))
        self.assertNotIn("missing.js", json.dumps(result))

    def test_missing_wheel_essentials_are_visible(self):
        artifact = self.read(zip_bytes([(DIST+"METADATA", b"Metadata-Version: 2.4\nName: fixture\nVersion: 1\n\n")]))
        self.assertFalse(artifact.checklist["essential_metadata_files"]["RECORD"])
        self.assertFalse(artifact.checklist["essential_metadata_files"]["WHEEL"])
        self.assertIsNone(artifact.record_check)

    def test_wheel_license_target_review_by_literal_path(self):
        files = wheel(record=False)
        files[DIST+"METADATA"] = b"Metadata-Version: 2.4\nName: fixture\nVersion: 1\nLicense-File: LICENSE\n\n"
        artifact = self.read(zip_bytes(list(files.items())))
        self.assertEqual(artifact.checklist["declared_license_targets"]["literal_target_not_found"], 1)

    def test_license_location_follows_the_metadata_version(self):
        def targets(version, declared, present):
            files = wheel(record=False)
            files[DIST+"METADATA"] = (f"Metadata-Version: {version}\nName: fixture\nVersion: 1\n" +
                                      "".join(f"License-File: {name}\n" for name in declared) + "\n").encode()
            files.update({DIST+name: b"text" for name in present})
            return self.read(zip_bytes(list(files.items()))).checklist["declared_license_targets"]
        found, absent = {"present": 1}, {"literal_target_not_found": 1}
        for version, declared, present, expected in (
            ("2.1", ["LICENSE"], ["LICENSE"], found),               # setuptools with wheel 0.42
            ("2.1", ["legal/NOTICE"], ["NOTICE"], found),           # the same, base name only
            ("2.1", ["legal/NOTICE"], ["legal/NOTICE"], found),
            ("2.3", ["LICENSE"], ["licenses/LICENSE"], found),      # hatchling
            ("2.4", ["LICENSE"], ["licenses/LICENSE"], found),
            ("2.1", ["LICENSE"], [], absent),
            ("2.1", ["LICENSE"], ["LICENSE.txt"], absent),
            ("2.1", ["docs/RECORD"], [], absent),
            ("2.1", ["docs/METADATA"], [], absent),
            ("2.1", ["x/INSTALLER"], ["INSTALLER"], absent),
            ("2.1", ["x/top_level.txt"], ["top_level.txt"], absent),
            ("2.1", ["a/LICENSE", "b/LICENSE"], ["LICENSE"], {"literal_target_not_found": 2}),
            ("2.4", ["LICENSE"], ["LICENSE"], absent),
            ("2.10", ["LICENSE"], ["LICENSE"], absent),
            ("3.0", ["LICENSE"], ["LICENSE"], absent),
        ):
            with self.subTest(version=version, declared=declared, present=present):
                self.assertEqual(targets(version, declared, present), expected)

    def test_sensitive_filename_payload_withheld_and_exact_inventory_inconclusive(self):
        data = zip_bytes(list(wheel({"safe.py": b"ok", ".env": b"TEST_SECRET_DATA"}).items()))
        original = pa._zip_payload
        names = []
        def spy(payload, record):
            names.append(record.info.orig_filename)
            return original(payload, record)
        with patch.object(pa, "_zip_payload", side_effect=spy):
            artifact = self.read(data)
        self.assertNotIn(".env", names)
        self.assertIsNone(artifact.members[".env"].digest)
        result = pa.inspect_artifact(artifact, private=True)
        encoded = json.dumps(result)
        self.assertNotIn(".env", encoded)
        self.assertNotIn("TEST_SECRET_DATA", encoded)
        self.assertIn("safe.py", encoded)
        self.assertFalse(result["archive"]["content_hashing_complete"])
        check = pa.verify_inventory(artifact, {"schema_version": 1, "members": []})
        self.assertEqual(check["status"], "inconclusive")
        comparison = self.compare(data, data)
        self.assertEqual(comparison["representation"], "incomplete_content_observation")
        self.assertIsNone(comparison["archive_bytes_equal"])

    def test_sensitive_tar_member_not_hashed(self):
        data = tar_bytes(npm([("package/index.js", b"a"), ("package/.npmrc", b"TEST_TOKEN")]))
        artifact = self.read(data)
        self.assertIsNone(artifact.members["package/.npmrc"].digest)
        output = pa.inspect_artifact(artifact, private=True)
        self.assertNotIn(".npmrc", json.dumps(output))
        self.assertNotIn("TEST_TOKEN", json.dumps(output))

    def test_zip_traversal_duplicate_alias_and_prefix_collisions(self):
        for names in (("../SECRET",), ("/absolute",), ("C:/x",), ("dir//file",),
                      ("NUL.txt",), ("file.",), ("same", "same"), ("A/x", "a/y"),
                      ("a", "a/sub"), ("e\u0301", "é")):
            with self.subTest(names=names), self.assertRaises(pa.ArtifactInputError):
                self.read(zip_bytes([(name, b"x") for name in names]))

    def test_zip_raw_backslash_names_are_rejected_on_every_platform(self):
        # CPython's Windows zipfile writer normalizes backslash to slash.
        # Construct an actual unsafe archive name by changing the same-length
        # local/central filename fields after writing a normal one. A raw
        # byte assertion means this regression cannot pass on a sanitized
        # fixture. Independent one-sided mutations exercise header agreement.
        clean = zip_bytes([("x/y", b"member")])
        central = clean.index(b"PK\x01\x02")
        local_name = 30
        central_name = central + 46
        self.assertEqual(clean[local_name:local_name + 3], b"x/y")
        self.assertEqual(clean[central_name:central_name + 3], b"x/y")
        self.assertIn("x/y", self.read(clean).members)
        for changed in ((local_name,), (central_name,), (local_name, central_name)):
            with self.subTest(changed=changed):
                data = bytearray(clean)
                for start in changed:
                    data[start:start + 3] = b"x\\y"
                    self.assertEqual(bytes(data[start:start + 3]), b"x\\y")
                with zipfile.ZipFile(io.BytesIO(data)) as archive:
                    # orig_filename is the decoded central directory field,
                    # not ZipInfo.filename (which may normalize separators).
                    self.assertEqual(archive.infolist()[0].orig_filename,
                                     "x\\y" if central_name in changed else "x/y")
                with self.assertRaises(pa.ArtifactInputError):
                    self.read(bytes(data))

    def test_zip_links_encryption_and_unsupported_format(self):
        info = zipfile.ZipInfo("SECRET_LINK")
        info.create_system = 3
        info.external_attr = (stat.S_IFLNK | 0o755) << 16
        with self.assertRaises(pa.ArtifactInputError):
            self.read(zip_bytes([(info, b"target")]))
        data = bytearray(zip_bytes([("x", b"a")]))
        central = data.index(b"PK\x01\x02")
        data[6] |= 1
        data[central+8] |= 1
        with self.assertRaisesRegex(pa.ArtifactInputError, "encrypted"):
            self.read(bytes(data))

    def test_zip_actual_inflation_limit_crc_and_overlap(self):
        data = bytearray(zip_bytes([("x", b"x"*1000)]))
        central = data.index(b"PK\x01\x02")
        struct.pack_into("<L", data, 22, 1)
        struct.pack_into("<L", data, central+24, 1)
        with self.assertRaisesRegex(pa.ArtifactInputError, "expanded"):
            self.read(bytes(data))
        data = bytearray(zip_bytes([("x", b"abc")], mode=zipfile.ZIP_STORED))
        data[31] = ord("z")
        with self.assertRaisesRegex(pa.ArtifactInputError, "checksum"):
            self.read(bytes(data))
        data = bytearray(zip_bytes([("x", b"a"), ("y", b"b")]))
        central = data.index(b"PK\x01\x02")
        struct.pack_into("<L", data, central+20, 999)
        with self.assertRaisesRegex(pa.ArtifactInputError, "overlapping"):
            self.read(bytes(data))

    def test_cross_archive_spelling_change_reported_without_matching(self):
        result = self.compare(zip_bytes([("Foo.py", b"x")]), zip_bytes([("foo.py", b"x")]))
        self.assertEqual(result["cross_archive_path_spelling_changes"], 1)
        self.assertEqual(result["counts"]["added"], 1)
        self.assertEqual(result["counts"]["removed"], 1)

    def test_tar_links_special_pax_and_traversal_rejected(self):
        for kind in (tarfile.SYMTYPE, tarfile.LNKTYPE, tarfile.FIFOTYPE):
            info = tarfile.TarInfo("package/SECRET_LINK")
            info.type = kind
            info.linkname = "target"
            with self.subTest(kind=kind), self.assertRaisesRegex(pa.ArtifactInputError, "linked"):
                self.read(tar_bytes([(info, b"")]))
        with self.assertRaises(pa.ArtifactInputError):
            self.read(tar_bytes([("package/../escape", b"x")]))
        with self.assertRaises(pa.ArtifactInputError):
            self.read(tar_bytes([("package/"+"x"*200, b"x")], fmt=tarfile.PAX_FORMAT))

    def test_tar_duplicate_alias_root_and_trailing_data(self):
        for names in (("package/x","package/x"), ("package/A/x","package/a/y"), ("other/x",)):
            with self.subTest(names=names), self.assertRaises(pa.ArtifactInputError):
                self.read(tar_bytes([(name,b"x") for name in names]))
        data = tar_bytes(npm(), compressed=False)
        with self.assertRaisesRegex(pa.ArtifactInputError, "trailing"):
            self.read(data + b"junk")
        with self.assertRaises(pa.ArtifactInputError):
            self.read(data[:512])

    def test_gzip_bounded_and_extra_streams(self):
        data = tar_bytes(npm())
        with patch.object(pa, "MAX_TAR_BYTES", 128), self.assertRaisesRegex(pa.ArtifactInputError, "expanded"):
            self.read(data)
        with self.assertRaisesRegex(pa.ArtifactInputError, "extra streams"):
            self.read(data + gzip.compress(b"another"))

    def test_file_count_size_budgets(self):
        data = zip_bytes([("a", b"x"), ("b", b"x")])
        with patch.object(pa, "MAX_MEMBERS", 1), self.assertRaises(pa.ArtifactInputError):
            self.read(data)
        with patch.object(pa, "MAX_MEMBER_BYTES", 1), self.assertRaises(pa.ArtifactInputError):
            self.read(zip_bytes([("a", b"xxx")]))
        with patch.object(pa, "MAX_ZIP_UNCOMPRESSED_BYTES", 1), self.assertRaises(pa.ArtifactInputError):
            self.read(data)

    def test_malformed_package_metadata_error_curated(self):
        data = tar_bytes([("package/package.json", b'{"name":"PRIVATE","name":"SECRET"}')])
        run = self.command("inspect", data, None, "--json")
        self.assertEqual(run.returncode, 2)
        self.assertEqual(json.loads(run.stdout)["status"], "inconclusive")
        self.assertNotIn(b"PRIVATE", run.stdout + run.stderr)
        self.assertNotIn(b"SECRET", run.stdout + run.stderr)

    def test_cli_verify_inventory_and_opt_in_names(self):
        data = zip_bytes(list(wheel({"PRIVATE_FILE": b"content"}).items()))
        artifact = self.read(data)
        inventory = {"schema_version": 1, "members": [
            {"path": p, "size": member.size, "sha256": member.digest} for p, member in artifact.members.items()]}
        run = self.command("verify-inventory", data, json.dumps(inventory).encode(), "--json")
        self.assertEqual(run.returncode, 0)
        self.assertEqual(json.loads(run.stdout)["status"], "exact_observed_match")
        self.assertNotIn(b"PRIVATE_FILE", run.stdout + run.stderr)
        run = self.command("inspect", data, None, "--json", "--show-private-names")
        self.assertIn(b"PRIVATE_FILE", run.stdout)

    def test_cli_invalid_args_do_not_leak(self):
        run = subprocess.run([sys.executable, "-m", "coverwhy_package_artifacts", "PRIVATE_ARG"],
                             check=False, capture_output=True)
        self.assertEqual(run.returncode, 2)
        self.assertNotIn(b"PRIVATE_ARG", run.stdout + run.stderr)

    def test_closed_pipe_subprocess_no_shutdown_failure(self):
        # Start with closed read end; on Windows communicate() must not start
        # a reader thread on the closed stream.
        self.path.write_bytes(zip_bytes(list(wheel().items())))
        args = [sys.executable, "-m", "coverwhy_package_artifacts", "inspect", str(self.path), "--json"]
        proc = subprocess.Popen(args, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
        assert proc.stdout is not None
        proc.stdout.close()
        proc.stdout = None
        _, errors = proc.communicate(timeout=10)
        self.assertEqual(proc.returncode, 0, errors)
        self.assertNotIn(b"Traceback", errors)
        self.assertNotIn(b"BrokenPipeError", errors)

    def test_closed_pipe_preserves_invalid_input_exit_two(self):
        self.path.write_bytes(b"not an archive")
        args = [sys.executable, "-m", "coverwhy_package_artifacts", "inspect", str(self.path), "--json"]
        proc = subprocess.Popen(args, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
        assert proc.stdout is not None
        proc.stdout.close()
        proc.stdout = None
        _, errors = proc.communicate(timeout=10)
        self.assertEqual(proc.returncode, 2, errors)
        self.assertNotIn(b"Traceback", errors)

    def test_windows_pipe_error_classification_restricts_einval(self):
        with patch.object(pa.os, "name", "nt"):
            err = OSError(errno.EINVAL, "simulated private error")
            self.assertTrue(pa._broken_stdout_error(err, True))
            self.assertFalse(pa._broken_stdout_error(err, False))
            self.assertFalse(pa._broken_stdout_error(OSError(errno.ENOSPC, "disk full"), True))
        self.assertTrue(pa._broken_stdout_error(BrokenPipeError(errno.EPIPE, "closed"), False))

    def test_failed_buffer_quarantine_even_when_flush_close_fail(self):
        stale = Mock(spec=io.TextIOBase)
        stale.fileno.return_value = 1
        stale.flush.side_effect = OSError(errno.EINVAL, "simulated persistent buffer")
        stale.close.side_effect = OSError(errno.EINVAL, "simulated bad handle")
        sink = Mock(spec=io.TextIOBase)
        sink.fileno.return_value = 9
        with patch.object(pa.sys, "stdout", stale), patch.object(pa.sys, "__stdout__", stale), \
                patch("coverwhy_safe_output.open", return_value=sink, create=True), patch.object(pa.os, "dup2") as redirect:
            pa._discard_failed_stdout()
            redirect.assert_called_once_with(9, 1)
            stale.flush.assert_called_once()
            stale.close.assert_called_once()
            self.assertIs(pa.sys.stdout, sink)
            self.assertIs(pa.sys.__stdout__, sink)

    def test_ordinary_output_error_exit_two_and_no_raw_error(self):
        self.path.write_bytes(zip_bytes(list(wheel().items())))
        # TextIOBase interface matches Python 3.14 argparse color probing.
        broken = Mock(spec=io.TextIOBase)
        broken.fileno.return_value = 1
        broken.isatty.return_value = False
        broken.encoding = "utf-8"
        broken.write.side_effect = OSError(errno.ENOSPC, "PRIVATE_OUTPUT_PATH")
        with patch.object(pa.sys, "stdout", broken), patch.object(pa.sys, "stderr", io.StringIO()) as errors, \
                patch.object(pa, "_stdout_is_pipe", return_value=False), \
                patch.object(pa, "_discard_failed_stdout") as discard:
            code = pa.main(["inspect", str(self.path), "--json"])
            self.assertEqual(code, 2)
            self.assertIn("Cannot write report output", errors.getvalue())
            self.assertNotIn("PRIVATE_OUTPUT_PATH", errors.getvalue())
            discard.assert_called_once()

    def test_native_producer_examples(self):
        directory = Path(__file__).parent / "examples" / "package-artifacts"
        result = pa.compare_artifacts(pa.read_artifact(str(directory/"base.whl")), pa.read_artifact(str(directory/"candidate.whl")))
        self.assertEqual(result["counts"]["added"], 1)
        self.assertEqual(result["compatibility_metadata_changes"]["requires_python"], "recorded_text_changed")
        self.assertEqual(result["base"]["wheel_record_check"]["status"], "matched_nonself_members")
        self.assertEqual(result["candidate"]["wheel_record_check"]["status"], "matched_nonself_members")
        result = pa.compare_artifacts(pa.read_artifact(str(directory/"base.tgz")), pa.read_artifact(str(directory/"candidate.tgz")))
        self.assertEqual(result["compatibility_metadata_changes"]["declarations"]["engines"]["changed"], 1)
        self.assertEqual(result["compatibility_metadata_changes"]["candidate_lifecycle_scripts_declared"], ["prepare"])

    def test_regular_files_only(self):
        self.path.write_bytes(zip_bytes([("x", b"x")]))
        try:
            self.head.symlink_to(self.path)
        except (OSError, NotImplementedError):
            self.skipTest("host cannot create symlinks")
        with self.assertRaisesRegex(pa.ArtifactInputError, "regular"):
            pa.read_artifact(str(self.head))

    @unittest.skipUnless(hasattr(os, "mkfifo"), "no FIFOs")
    def test_fifo_rejected_before_open(self):
        os.mkfifo(self.path)
        with patch.object(pa.os, "open", side_effect=AssertionError("not opened")):
            with self.assertRaisesRegex(pa.ArtifactInputError, "regular"):
                pa.read_artifact(str(self.path))


if __name__ == "__main__":
    unittest.main()
