"""Resolve reviewed static example data beside the trusted preview module."""
from __future__ import annotations

from contextlib import contextmanager
import hashlib
import os
from pathlib import Path, PurePosixPath
import stat
import tempfile
from typing import Iterator


def example_path(relative: str) -> Path:
    """Return a bundled example path in a source checkout or installed wheel.

    This accepts only trusted relative names supplied by preview code. It
    never searches the caller's current directory, home, or project.
    """
    path = PurePosixPath(relative)
    if (not relative or path.is_absolute() or ".." in path.parts
            or "\\" in relative or ":" in relative or not path.parts):
        raise ValueError("invalid bundled example identity")
    root = Path(__file__).resolve().parent
    installed = root / "coverwhy_preview_assets"
    source = root / "examples"
    assets = installed if (installed / "__init__.py").is_file() else source
    return assets.joinpath(*path.parts)


def workbench_path() -> Path:
    """Resolve the reviewed workbench without starting a browser or server."""
    root = Path(__file__).resolve().parent
    installed = root / "coverwhy_workbench_assets"
    source = root / "docs"
    assets = installed if (installed / "__init__.py").is_file() else source
    return assets / "product-diagnostics-workbench.html"


# Exact static workspace reports included in the reviewed example inventory.
# Do not accept arbitrary caller-selected filenames here. uv may hardlink
# package data from its cache, so even trusted example assets can have nlink
# > 1. The normal workspace/doctor input guards must keep rejecting links.
_WORKSPACE_REPORTS = {
    "workspace-kits/dotnet/base/TestResults/coverage.cobertura.xml": (13556, "80a71e51db64f589e1776a5c1d3d737910ba2caa4899678c36e507d92ce73607"),
    "workspace-kits/dotnet/head/TestResults/coverage.cobertura.xml": (13587, "5d2ea4ccea34769059a273a5634c83521e95f259a99cc2c4dde9c76c13212017"),
    "workspace-kits/go/base/coverage.out": (129, "40c03bf7c71f62a6809be62e33c7aff60f600c30d960af0cc7382f929f4f74e8"),
    "workspace-kits/go/head/coverage.out": (129, "1734f4b3a1a8d4fb0d0967deeb4831c7b0501e4de626da65f0a45ecf8d328cab"),
    "workspace-kits/java/base/target/surefire-reports/TEST-PriceTest.xml": (454, "3da32a819d8e52308098e0a61fbbbcbbd958c5cc29641467a5142a33b64640f8"),
    "workspace-kits/java/head/target/surefire-reports/TEST-PriceTest.xml": (1076, "299e0ee42f779d0d74e771d0ed59da51ccb9ea02128c62d7f46eb94711510d93"),
    "workspace-kits/jest/base/coverage/lcov.info": (142, "eb8b167bfb35b2e0d30fe6e5f92853dc62fa25311a0ebd5ead209e593fbb63b5"),
    "workspace-kits/jest/head/coverage/lcov.info": (142, "a5e0df307503e83fde1f5aca41c70002c96dac2a2298a2c743d81a614bd57da3"),
    "workspace-kits/python/base/coverage.json": (1740, "ad52b23ccd5fbc9801dd00278d1aa7ff41cb97ab1d52abfe4d15442e6600f153"),
    "workspace-kits/python/base/reports/junit.xml": (290, "f766f0e01998c3395b78d3ff5ec63e2efcd9d2a521114e0e895c60f5d7dc2dde"),
    "workspace-kits/python/head/coverage.json": (1736, "b4c792391a1552a10e8e131962d4bff04e09d91a5a162c1e5e1d89d75e99a052"),
    "workspace-kits/python/head/reports/junit.xml": (359, "d554894266cd174683d1753e05271f50eac4c864312b7cbd9d492832abe7d1ea"),
}


def _read_workspace_example(relative: str) -> bytes:
    """Read one fixed-size, digest-verified trusted packaged regular file.

    Only this private bundled-asset reader permits hardlinks; not links,
    reparse points, devices, changed names or unreviewed bytes. Use the same
    held-directory and Windows no-delete handle primitive as workspace input.
    """
    from coverwhy_workspace.safeio import directory, linked, _windows_lock

    size, expected = _WORKSPACE_REPORTS[relative]
    path = example_path(relative)

    def check(info: os.stat_result) -> None:
        if linked(info) or not stat.S_ISREG(info.st_mode) or info.st_size != size:
            raise ValueError("bundled workspace example has an unexpected type or size")

    with directory(path.parent) as folder:
        before = folder.stat(path.name)
        check(before)
        fd = (_windows_lock(folder.path / path.name, False) if os.name == "nt" else
              os.open(path.name, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=folder.fd))
        with os.fdopen(fd, "rb") as stream:
            opened = os.fstat(stream.fileno())
            check(opened)
            if not os.path.samestat(before, opened):
                raise ValueError("bundled workspace example changed while opening")
            data = stream.read(size + 1)
            end = os.fstat(stream.fileno())
            check(end)
            after = folder.stat(path.name)
            check(after)
            # Compare timestamps only between identical stat APIs; Windows
            # path and held-handle timestamp formats can differ legitimately.
            for original, current in ((opened, end), (before, after)):
                if (not os.path.samestat(original, current)
                        or original.st_mtime_ns != current.st_mtime_ns
                        or original.st_ctime_ns != current.st_ctime_ns):
                    raise ValueError("bundled workspace example changed while reading")
    if len(data) != size or hashlib.sha256(data).hexdigest() != expected:
        raise ValueError("bundled workspace example bytes do not match the reviewed inventory")
    return data


@contextmanager
def workspace_examples() -> Iterator[Path]:
    """Materialize the exact reviewed report inventory, never caller inputs.

    Fresh private temp root, bounded copies of verified bytes, exclusive
    regular-file creates, no recursive copy/extraction and cleanup on exit.
    The yielded path is the workspace-kits root, not the installed asset dir.
    """
    from coverwhy_workspace.safeio import directory

    with tempfile.TemporaryDirectory(prefix="coverwhy-workspace-demo-") as temporary:
        root = Path(temporary).resolve()
        for relative in _WORKSPACE_REPORTS:
            data = _read_workspace_example(relative)
            target = root.joinpath(*PurePosixPath(relative).parts)
            target.parent.mkdir(parents=True, exist_ok=True)
            with directory(target.parent) as folder:
                folder.create(target.name, data)
                info = folder.stat(target.name)
                if not stat.S_ISREG(info.st_mode) or info.st_nlink != 1 or info.st_size != len(data):
                    raise OSError("bundled workspace example copy unavailable")
        yield root / "workspace-kits"
