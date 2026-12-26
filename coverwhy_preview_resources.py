"""Resolve reviewed static example data beside the trusted preview module."""
from __future__ import annotations

from pathlib import Path, PurePosixPath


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
