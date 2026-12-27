"""Local verification of the exact already-built files intended for upload.

No publication, network API, tag creation, or release authorization. Only run
against a reviewed trusted checkout/build environment.
"""
from __future__ import annotations

import argparse
import configparser
import gzip
import hashlib
import io
import json
import os
import re
import stat
import subprocess
import sys
import tarfile
import tempfile
import zipfile
from email.parser import BytesParser
from pathlib import Path, PurePosixPath
from typing import Any

from release_preflight import (
    ROOT,
    SCRIPTS,
    SHA,
    VERSION,
    PreflightError,
    _cli_version,
    _command,
    _git,
    _installed_smoke,
    _only,
    _project_version,
    check_tree_bytes,
    read_receipt,
)

MAX_ARTIFACT = 32 * 1024 * 1024
MAX_EXPANDED = 64 * 1024 * 1024
MAX_MEMBERS = 4096
# The current setuptools sdist contract: exact runtime/assets plus these
# reviewed build/readme/test sources. An intentional inventory change must
# update this list along with the wheel manifest.
SDIST_SOURCE_EXTRAS = {
    "LICENSE", "PACKAGE.md", "README.md", "pyproject.toml",
    "tests/testhealth_benchmark.py", "tests/testhealth_native.py",
    "tests/testhealth_public.py",
}
EGG = "coverwhy.egg-info/"
SDIST_GENERATED = {
    "PKG-INFO", "setup.cfg", EGG + "PKG-INFO", EGG + "SOURCES.txt",
    EGG + "dependency_links.txt", EGG + "entry_points.txt", EGG + "top_level.txt",
}
RECEIPT_SCHEMA = "coverwhy-release-upload-verification-v1"


def artifact_names(version: str) -> tuple[str, str]:
    if not VERSION.fullmatch(version):
        raise PreflightError("expected exact X.Y.Z or X.Y.ZrcN version")
    return f"coverwhy-{version}-py3-none-any.whl", f"coverwhy-{version}.tar.gz"


def _regular(info: os.stat_result, mode: int) -> bool:
    return stat.S_IFMT(info.st_mode) == mode and not (
        getattr(info, "st_file_attributes", 0) & getattr(stat, "FILE_ATTRIBUTE_REPARSE_POINT", 0)
    )


def read_artifact(path: Path) -> bytes:
    before = path.lstat()
    if not _regular(before, stat.S_IFREG) or not 0 < before.st_size <= MAX_ARTIFACT:
        raise PreflightError("distribution must be a bounded nonempty regular file")
    with path.open("rb") as stream:
        opened = os.fstat(stream.fileno())
        if not _regular(opened, stat.S_IFREG) or not os.path.samestat(before, opened):
            raise PreflightError("distribution changed while opening")
        value = stream.read(MAX_ARTIFACT + 1)
        after = os.fstat(stream.fileno())
    current = path.lstat()
    if (len(value) != before.st_size or len(value) > MAX_ARTIFACT
            or any(not _regular(info, stat.S_IFREG) or not os.path.samestat(before, info)
                   or info.st_size != before.st_size or info.st_mtime_ns != before.st_mtime_ns
                   for info in (opened, after, current))):
        raise PreflightError("distribution changed while reading")
    return value


def read_dist(directory: Path, version: str) -> dict[str, bytes]:
    names = artifact_names(version)
    if not _regular(directory.lstat(), stat.S_IFDIR):
        raise PreflightError("distribution directory must be a real directory")
    if {item.name for item in directory.iterdir()} != set(names):
        raise PreflightError("distribution directory must contain exactly the expected wheel and sdist")
    return {name: read_artifact(directory / name) for name in names}


def fingerprints(files: dict[str, bytes]) -> dict[str, dict[str, Any]]:
    return {name: {"sha256": hashlib.sha256(data).hexdigest(), "size": len(data)}
            for name, data in files.items()}


def _safe_name(name: str) -> bool:
    part = PurePosixPath(name)
    return bool(name and not part.is_absolute() and part.as_posix() == name
                and ".." not in part.parts and "\\" not in name and ":" not in name
                and not any(ord(ch) < 32 or ord(ch) == 127 for ch in name))


def _ref_identity(commit: str, tree: str, version: str, ref: str, target: str) -> None:
    if not SHA.fullmatch(commit) or not SHA.fullmatch(tree):
        raise PreflightError("require full reviewed commit and tree SHA")
    artifact_names(version)
    if target not in ("testpypi", "pypi"):
        raise PreflightError("expected explicit testpypi or pypi target")
    expected_tag = f"refs/tags/v{version}"
    # Do not treat a staging branch as a production tag, or allow any
    # arbitrary tag to stand in for the actual metadata version.
    if ref != expected_tag and (target != "testpypi" or not ref.startswith("refs/heads/")):
        raise PreflightError("production requires the exact version tag; staging accepts an exact branch or version tag")


def verified_checkout(root: Path, commit: str, tree: str, version: str,
                      ref: str, target: str) -> dict[str, Any]:
    _ref_identity(commit, tree, version, ref, target)
    if _git(root, "rev-parse", "--verify", "HEAD^{commit}") != commit or _git(root, "rev-parse", "HEAD^{tree}") != tree:
        raise PreflightError("checked-out commit/tree differs from reviewed release identity")
    if os.environ.get("GITHUB_SHA", commit) != commit or os.environ.get("GITHUB_REF", ref) != ref:
        raise PreflightError("workflow event commit/ref differs from declared release identity")
    _git(root, "check-ref-format", ref)
    if _git(root, "rev-parse", "--verify", ref + "^{commit}") != commit:
        raise PreflightError("declared Git ref does not resolve to the reviewed commit")
    if _git(root, "status", "--porcelain=v1", "--untracked-files=all"):
        raise PreflightError("release checkout is not clean")
    tracked = check_tree_bytes(root)
    manifest_path = root / "tests/platform_package_manifest.json"
    manifest = read_receipt(manifest_path)
    if (_project_version((root / "pyproject.toml").read_text(encoding="utf-8")) != version
            or _cli_version((root / "coverwhy.py").read_text(encoding="utf-8")) != version
            or manifest.get("name") != "coverwhy" or manifest.get("version") != version
            or manifest.get("requires_python") != ">=3.9" or manifest.get("requires_dist") != []
            or manifest.get("scripts") != SCRIPTS or not isinstance(manifest.get("files"), dict)
            or not manifest["files"] or any(
                not isinstance(source, str) or not _safe_name(member) or not _safe_name(source)
                for member, source in manifest["files"].items())):
        raise PreflightError("release project, CLI and reviewed package manifest disagree")
    return {"candidate_commit": commit, "candidate_tree": tree, "version": version,
            "ref": ref, "target": target, "tracked_blobs_verified": tracked,
            "manifest_sha256": hashlib.sha256(manifest_path.read_bytes()).hexdigest()}


def _metadata(data: bytes, version: str) -> None:
    headers = BytesParser().parsebytes(data)
    for key, value in (("Name", "coverwhy"), ("Version", version), ("Requires-Python", ">=3.9")):
        if headers.get_all(key, []) != [value]:
            raise PreflightError("distribution identity or compatibility metadata differs")
    if headers.defects or headers.get_all("Requires-Dist", []) or headers.get_all("Provides-Extra", []):
        raise PreflightError("malformed or unexpected dependency metadata")


def _project_table(text: str, name: str) -> str:
    # Continue the existing verifier's canonical PEP 621 spelling contract.
    # Do not guess dynamic metadata or alternate TOML spellings. Supporting
    # them requires review rather than an extra runtime dependency.
    sections = re.findall(r"(?ms)^\[" + re.escape(name) + r"\][ \t]*\r?\n(.*?)(?=^\[|\Z)", text)
    if len(sections) != 1:
        raise PreflightError("expected one canonical project metadata table")
    return sections[0]


def _literal_value(raw: str) -> str:
    match = re.fullmatch(r'[ \t]*"([^"\r\n]+)"[ \t]*', raw)
    if not match or "\\" in match.group(1) or any(ord(ch) < 32 or ord(ch) == 127 for ch in match.group(1)):
        raise PreflightError("expected literal reviewed project metadata")
    return match.group(1)


def _declared_public_metadata(root: Path) -> dict[str, list[str]]:
    text = (root / "pyproject.toml").read_text(encoding="utf-8")
    project = _project_table(text, "project")

    def literal(key: str) -> str:
        values = re.findall(r"(?m)^" + re.escape(key) + r"[ \t]*=([^\r\n]*)$", project)
        if len(values) != 1:
            raise PreflightError("expected unique reviewed project metadata field")
        return _literal_value(values[0])

    urls = []
    labels = set()
    for line in _project_table(text, "project.urls").splitlines():
        if not line.strip():
            continue
        matched = re.fullmatch(r"([A-Za-z][A-Za-z0-9_-]*)[ \t]*=(.*)", line)
        if not matched or matched.group(1).casefold() in labels:
            raise PreflightError("expected unique canonical project URL metadata")
        labels.add(matched.group(1).casefold())
        urls.append(f"{matched.group(1)}, {_literal_value(matched.group(2))}")
    if not urls:
        raise PreflightError("expected explicit reviewed project URLs")
    return {"Name": [literal("name")], "Version": [literal("version")],
            "Requires-Python": [literal("requires-python")],
            "License-Expression": [literal("license")], "License-File": ["LICENSE"],
            "Project-URL": urls}


def _verify_public_metadata(data: bytes, root: Path) -> None:
    headers = BytesParser().parsebytes(data)
    for key, values in _declared_public_metadata(root).items():
        if sorted(headers.get_all(key, [])) != sorted(values):
            raise PreflightError("wheel public metadata differs from reviewed project metadata")
    if headers.get_all("License", []) or headers.get_all("Home-page", []) or headers.get_all("Download-URL", []):
        raise PreflightError("wheel contains conflicting legacy public metadata")


def _wheel_generated(data: bytes, version: str, root: Path, manifest: dict[str, Any]) -> dict[str, bytes]:
    prefix = f"coverwhy-{version}.dist-info/"
    with zipfile.ZipFile(io.BytesIO(data)) as archive:
        entries = archive.infolist()
        if len(entries) > MAX_MEMBERS or sum(i.file_size for i in entries) > MAX_EXPANDED:
            raise PreflightError("wheel exceeds member or expanded-byte limit")
        by_name = {i.filename for i in entries}
        if len(by_name) != len(entries) or any(not _safe_name(name) for name in by_name):
            raise PreflightError("wheel has duplicate or unsupported member names")
        # The existing independent verifier additionally checks exact member
        # set, types, source bytes, metadata, entry points and every RECORD row.
        result = {name: archive.read(prefix + name) for name in ("METADATA", "entry_points.txt", "top_level.txt")}
        _metadata(result["METADATA"], version)
        _verify_public_metadata(result["METADATA"], root)
        if result["METADATA"].partition(b"\n\n")[2] != (root / "PACKAGE.md").read_bytes():
            raise PreflightError("wheel description differs from reviewed package README")
        wheel = BytesParser().parsebytes(archive.read(prefix + "WHEEL"))
        if wheel.get_all("Root-Is-Purelib", []) != ["true"] or wheel.get_all("Tag", []) != ["py3-none-any"]:
            raise PreflightError("duplicate or unexpected wheel tag metadata")
        top = result["top_level.txt"].decode("utf-8").splitlines()
        expected_top = {name.split("/", 1)[0].removesuffix(".py") for name in manifest["files"]}
        if len(top) != len(set(top)) or set(top) != expected_top:
            raise PreflightError("wheel top-level inventory differs from reviewed package")
        return result


def _verify_generated_sdist(generated: dict[str, bytes], names: set[str],
                            wheel: dict[str, bytes], version: str) -> None:
    _metadata(generated["PKG-INFO"], version)
    if (generated["PKG-INFO"] != wheel["METADATA"] or generated[EGG + "PKG-INFO"] != wheel["METADATA"]
            or generated[EGG + "entry_points.txt"] != wheel["entry_points.txt"]
            or generated[EGG + "top_level.txt"] != wheel["top_level.txt"]
            or generated[EGG + "dependency_links.txt"] != b"\n"):
        raise PreflightError("sdist generated metadata differs from the verified wheel")
    source_names = generated[EGG + "SOURCES.txt"].decode("utf-8").splitlines()
    if len(source_names) != len(set(source_names)) or set(source_names) != names - {"PKG-INFO", "setup.cfg"}:
        raise PreflightError("sdist generated source inventory differs")
    # The backend inserts only this setup.cfg. Do not execute a source
    # rebuild until arbitrary extra config, backend hooks and sources have
    # been excluded. This is a narrow setuptools contract, not arbitrary sdist support.
    config = configparser.ConfigParser(interpolation=None, strict=True)
    config.read_string(generated["setup.cfg"].decode("utf-8"))
    if (config.defaults() or config.sections() != ["egg_info"]
            or dict(config["egg_info"]) != {"tag_build": "", "tag_date": "0"}):
        raise PreflightError("sdist generated setup configuration differs")


def verify_sdist(data: bytes, version: str, root: Path, manifest: dict[str, Any],
                 wheel_metadata: dict[str, bytes]) -> int:
    # Bound the entire gzip expansion before tarfile processes headers,
    # including extended metadata. Read files, never extract to the checkout.
    with gzip.GzipFile(fileobj=io.BytesIO(data)) as compressed:
        expanded = compressed.read(MAX_EXPANDED + 1)
    if len(expanded) > MAX_EXPANDED:
        raise PreflightError("sdist exceeds expanded-byte limit")
    source = set(manifest["files"].values()) | SDIST_SOURCE_EXTRAS
    expected = source | SDIST_GENERATED
    prefix = f"coverwhy-{version}"
    dirs = {prefix} | {str(parent) for name in expected
                      for parent in PurePosixPath(prefix, name).parents if str(parent) != "."}
    seen: set[str] = set()
    regular: set[str] = set()
    generated: dict[str, bytes] = {}
    with tarfile.open(fileobj=io.BytesIO(expanded), mode="r:") as archive:
        for member in archive:
            name = member.name
            if len(seen) >= MAX_MEMBERS or name in seen or not _safe_name(name):
                raise PreflightError("sdist has excess, duplicate or unsafe members")
            seen.add(name)
            if member.isdir():
                if name not in dirs or member.size:
                    raise PreflightError("sdist contains unexpected directory")
                continue
            relative = name.partition("/")[2]
            if (member.type not in (tarfile.REGTYPE, tarfile.AREGTYPE) or member.sparse is not None
                    or not 0 <= member.size <= MAX_EXPANDED or not name.startswith(prefix + "/")
                    or relative not in expected):
                raise PreflightError("sdist contains unexpected or nonregular member")
            stream = archive.extractfile(member)
            if stream is None:
                raise PreflightError("cannot read sdist member")
            with stream:
                contents = stream.read()
            if len(contents) != member.size:
                raise PreflightError("sdist member is incomplete")
            regular.add(relative)
            if relative in source:
                if contents != (root / relative).read_bytes():
                    raise PreflightError("sdist build source, runtime or asset bytes differ from reviewed checkout")
            else:
                generated[relative] = contents
        if len(expanded) - archive.offset < 1024 or any(expanded[archive.offset:]):
            raise PreflightError("sdist tar terminator is missing or has unexpected trailing data")
    if regular != expected:
        raise PreflightError("sdist file inventory differs from the reviewed source contract")
    _verify_generated_sdist(generated, expected, wheel_metadata, version)
    return len(source)


def verify_download(directory: Path, receipt: dict[str, Any], version: str,
                    commit: str, tree: str, ref: str, target: str) -> None:
    # Receipts are not signatures. Use only output from the trusted build
    # job in the same approved run (or an independently retained local receipt).
    _ref_identity(commit, tree, version, ref, target)
    if (receipt.get("schema") != RECEIPT_SCHEMA or receipt.get("candidate_commit") != commit
            or receipt.get("candidate_tree") != tree or receipt.get("version") != version
            or receipt.get("ref") != ref or receipt.get("target") != target
            or receipt.get("release_authorized") is not False
            or receipt.get("offline_installed_smoke") is not True):
        raise PreflightError("upload verification receipt differs from the expected build identity")
    actual = fingerprints(read_dist(directory, version))
    declared = receipt.get("artifacts")
    if (not isinstance(declared, dict) or any(
            not isinstance(item, dict) or type(item.get("size")) is not int
            for item in declared.values()) or actual != declared):
        raise PreflightError("downloaded distribution names, sizes or hashes differ from the verified build")


def verify_upload(root: Path, directory: Path, commit: str, tree: str, version: str,
                  ref: str, target: str) -> dict[str, Any]:
    checkout = verified_checkout(root, commit, tree, version, ref, target)
    files = read_dist(directory, version)
    expected_fingerprints = fingerprints(files)
    wheel_name, sdist_name = artifact_names(version)
    manifest = read_receipt(root / "tests/platform_package_manifest.json")
    with tempfile.TemporaryDirectory(prefix="coverwhy-upload-verification-") as name:
        temp = Path(name).resolve()
        neutral = temp / "neutral"
        neutral.mkdir()
        wheel, sdist = temp / wheel_name, temp / sdist_name
        wheel.write_bytes(files[wheel_name])
        sdist.write_bytes(files[sdist_name])
        metadata = _wheel_generated(files[wheel_name], version, root, manifest)
        verifier = str(root / "tests/verify_platform_wheel.py")
        _command([sys.executable, "-I", verifier, str(wheel)], neutral)
        source_count = verify_sdist(files[sdist_name], version, root, manifest, metadata)
        _command([sys.executable, "-m", "twine", "check", "--strict", str(wheel), str(sdist)], neutral)
        rebuilt_dir = temp / "sdist-wheel"
        _command([sys.executable, "-m", "pip", "wheel", "--no-index", "--no-deps", "--no-build-isolation",
                  "--wheel-dir", str(rebuilt_dir), str(sdist)], neutral, timeout=300)
        rebuilt = _only(rebuilt_dir, "*.whl")
        _command([sys.executable, "-I", verifier, str(rebuilt)], neutral)
        # Matching wheel/PKG-INFO copies and recomputed RECORD hashes do
        # not establish authoritative generated metadata. The rebuilt wheel
        # comes from the already verified build sources; compare its actual
        # generated metadata and entry-point/top-level files as well, before
        # installing either wheel. This uses the same trusted build toolchain.
        if _wheel_generated(read_artifact(rebuilt), version, root, manifest) != metadata:
            raise PreflightError("upload metadata differs from the wheel rebuilt from reviewed sdist sources")
        _installed_smoke(root, wheel, version, neutral, temp / "wheel-env")
        _installed_smoke(root, rebuilt, version, neutral, temp / "sdist-env")
        if fingerprints({wheel_name: read_artifact(wheel), sdist_name: read_artifact(sdist)}) != expected_fingerprints:
            raise PreflightError("verification copies changed during checks")
    if (verified_checkout(root, commit, tree, version, ref, target) != checkout
            or fingerprints(read_dist(directory, version)) != expected_fingerprints):
        raise PreflightError("checkout or actual upload artifacts changed during verification")
    return {**checkout, "schema": RECEIPT_SCHEMA, "artifacts": expected_fingerprints,
            "verified_sdist_sources": source_count, "offline_installed_smoke": True,
            "release_authorized": False}


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    sub = parser.add_subparsers(dest="command", required=True)
    for command in ("verify", "download"):
        selected = sub.add_parser(command, allow_abbrev=False)
        selected.add_argument("--dist", type=Path, required=True)
        selected.add_argument("--commit", required=True)
        selected.add_argument("--tree", required=True)
        selected.add_argument("--version", required=True)
        selected.add_argument("--ref", required=True)
        selected.add_argument("--target", choices=("testpypi", "pypi"), required=True)
        if command == "download":
            selected.add_argument("--receipt", type=Path, required=True)
    args = parser.parse_args(argv)
    try:
        identity = (args.commit, args.tree, args.version, args.ref, args.target)
        if args.command == "verify":
            result = verify_upload(ROOT, args.dist.absolute(), *identity)
        else:
            verify_download(args.dist.absolute(), read_receipt(args.receipt), args.version,
                            args.commit, args.tree, args.ref, args.target)
            result = {"download_matches_verified_build": True, "release_authorized": False}
        print(json.dumps(result, sort_keys=True))
        return 0
    except (OSError, ValueError, KeyError, TypeError, subprocess.SubprocessError,
            SyntaxError, EOFError, RuntimeError, OverflowError, tarfile.TarError, zipfile.BadZipFile, configparser.Error) as exc:
        detail = str(exc) if isinstance(exc, PreflightError) else "local artifact verification could not complete"
        print(f"Release upload verification incomplete: {detail}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
