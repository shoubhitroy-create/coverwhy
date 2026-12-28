"""Verify exact local-preview wheel contents against independent source inventory."""
from __future__ import annotations

import argparse
import base64
import configparser
import csv
from email.parser import BytesParser
import hashlib
import io
import json
from pathlib import Path, PurePosixPath
import stat
from typing import Any
from zipfile import ZipFile


ROOT = Path(__file__).resolve().parent.parent


def load_manifest() -> dict[str, Any]:
    return json.loads((ROOT / "tests/platform_package_manifest.json").read_text(encoding="utf-8"))


def _safe_name(value: str) -> bool:
    path = PurePosixPath(value)
    return bool(value and not path.is_absolute() and ".." not in path.parts and "\\" not in value and ":" not in value)


def verify(path: Path) -> dict[str, Any]:
    manifest = load_manifest()
    files = manifest["files"]
    if any(not _safe_name(key) or not _safe_name(value) for key, value in files.items()):
        raise ValueError("Unsafe recorded package inventory path")
    expected_dist = f"{manifest['name']}-{manifest['version']}.dist-info"
    metadata = {expected_dist + "/" + name for name in
                ("METADATA", "WHEEL", "entry_points.txt", "top_level.txt", "RECORD", "licenses/LICENSE")}
    with ZipFile(path) as archive:
        names = archive.namelist()
        if len(set(names)) != len(names) or set(names) != set(files) | metadata:
            raise ValueError("Wheel inventory differs from reviewed manifest")
        for item in archive.infolist():
            if not _safe_name(item.filename) or item.is_dir() or stat.S_IFMT(item.external_attr >> 16) not in (0, stat.S_IFREG):
                raise ValueError("Wheel contains unsupported member structure")
        if archive.testzip() is not None:
            raise ValueError("Wheel archive integrity check failed")
        for member, source in files.items():
            if archive.read(member) != (ROOT / source).read_bytes():
                raise ValueError("Wheel runtime module or example bytes differ from the reviewed source")
        info = BytesParser().parsebytes(archive.read(expected_dist + "/METADATA"))
        if (info["Name"] != manifest["name"] or info["Version"] != manifest["version"]
                or info["Requires-Python"] != manifest["requires_python"]
                or info.get_all("Requires-Dist", []) != manifest["requires_dist"]):
            raise ValueError("Unexpected distribution name, version, Python compatibility or dependencies")
        wheel = BytesParser().parsebytes(archive.read(expected_dist + "/WHEEL"))
        if wheel["Root-Is-Purelib"] != "true" or wheel.get_all("Tag", []) != ["py3-none-any"]:
            raise ValueError("Expected pure no-platform-specific wheel")
        config = configparser.ConfigParser(interpolation=None)
        config.read_string(archive.read(expected_dist + "/entry_points.txt").decode("utf-8"))
        if config.sections() != ["console_scripts"] or dict(config["console_scripts"]) != manifest["scripts"]:
            raise ValueError("Unexpected installed console scripts")
        if archive.read(expected_dist + "/licenses/LICENSE") != (ROOT / "LICENSE").read_bytes():
            raise ValueError("Package license differs from source")
        record_name = expected_dist + "/RECORD"
        rows = list(csv.reader(io.StringIO(archive.read(record_name).decode("utf-8"))))
        if any(len(row) != 3 for row in rows):
            raise ValueError("Invalid RECORD row")
        if {row[0] for row in rows} != set(names) or len(rows) != len(names):
            raise ValueError("Wheel RECORD does not exactly cover its members")
        for member, digest, size in rows:
            if member == record_name:
                if digest or size:
                    raise ValueError("Unexpected self hash in RECORD")
                continue
            data = archive.read(member)
            expected_hash = "sha256=" + base64.urlsafe_b64encode(hashlib.sha256(data).digest()).decode("ascii").rstrip("=")
            if digest != expected_hash or size != str(len(data)):
                raise ValueError("Wheel RECORD digest or length differs")
    return {"verified_runtime_and_asset_files": len(files), "verified_archive_members": len(names),
            "console_scripts": sorted(manifest["scripts"]), "requires_dist": manifest["requires_dist"],
            "version": manifest["version"], "wheel_sha256": hashlib.sha256(path.read_bytes()).hexdigest()}


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("wheel", type=Path)
    args = parser.parse_args()
    print(json.dumps(verify(args.wheel), sort_keys=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
