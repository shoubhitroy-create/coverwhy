#!/usr/bin/env python3
"""Generate real two-revision walkthrough fixtures using coverage.py and go test.

Run from the repository root with a Python environment that has `coverage`
installed (and `go` on PATH for the Go example):

    python3 examples/walkthrough/generate.py

All fixtures use only the Python standard library + coverage.py (no pytest) and
a minimal Go module. No network access is required.
"""

from __future__ import annotations

import difflib
import json
import os
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent


def _run(cmd: list[str], cwd: Path, env: dict[str, str] | None = None) -> None:
    subprocess.run(cmd, cwd=cwd, env=env, check=True, capture_output=True)


def _normalize_coverage_json(raw: dict) -> dict:
    """Drop volatile timestamps so regenerated fixtures stay diff-friendly."""
    meta = dict(raw.get("meta", {}))
    meta.pop("timestamp", None)
    data = dict(raw)
    data["meta"] = meta
    # Normalize Windows separators if ever regenerated on Windows.
    files = {}
    for key in sorted(data.get("files", {})):
        files[key.replace("\\", "/")] = data["files"][key]
    data["files"] = files
    return data


def _write_coverage_json(proj: Path, out_path: Path) -> None:
    cfg = proj / ".coveragerc"
    cfg.write_text("[run]\nrelative_files = true\nsource = .\nomit = test_*.py\n", encoding="utf-8")
    env = os.environ.copy()
    env["COVERAGE_FILE"] = str(proj / ".coverage")
    _run([sys.executable, "-m", "coverage", "erase"], cwd=proj, env=env)
    _run([sys.executable, "-m", "coverage", "run", "--rcfile=.coveragerc", "-m", "unittest", "discover", "-q"], cwd=proj, env=env)
    tmp_json = proj / "coverage.json"
    _run([sys.executable, "-m", "coverage", "json", "--rcfile=.coveragerc", "-o", str(tmp_json)], cwd=proj, env=env)
    data = _normalize_coverage_json(json.loads(tmp_json.read_text(encoding="utf-8")))
    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_text(json.dumps(data, indent=2, sort_keys=True) + "\n", encoding="utf-8")


def build_python_excluded_jump() -> None:
    """Headline % jumps without adding any tests because uncovered lines get excluded."""
    dest = ROOT / "python-excluded-jump"
    if dest.exists():
        shutil.rmtree(dest)
    dest.mkdir(parents=True)

    app_base = """\
def parse_port(raw):
    value = int(raw)
    if value <= 0 or value > 65535:
        raise ValueError("port out of range")
    return value


def format_endpoint(host, raw_port):
    port = parse_port(raw_port)
    return f"{host}:{port}"


def debug_banner(host, port):
    label = f"{host}:{port}"
    return f"[debug] listening on {label}"
"""
    app_head = """\
def parse_port(raw):
    value = int(raw)
    if value <= 0 or value > 65535:  # pragma: no cover
        raise ValueError("port out of range")
    return value


def format_endpoint(host, raw_port):
    port = parse_port(raw_port)
    return f"{host}:{port}"


def debug_banner(host, port):  # pragma: no cover
    label = f"{host}:{port}"
    return f"[debug] listening on {label}"
"""
    tests = """\
import unittest
from app import format_endpoint


class EndpointTests(unittest.TestCase):
    def test_valid(self):
        self.assertEqual(format_endpoint("localhost", "8080"), "localhost:8080")


if __name__ == "__main__":
    unittest.main()
"""

    with tempfile.TemporaryDirectory() as td:
        base_dir = Path(td) / "base"
        head_dir = Path(td) / "head"
        base_dir.mkdir()
        head_dir.mkdir()
        (base_dir / "app.py").write_text(app_base, encoding="utf-8")
        (base_dir / "test_app.py").write_text(tests, encoding="utf-8")
        (head_dir / "app.py").write_text(app_head, encoding="utf-8")
        (head_dir / "test_app.py").write_text(tests, encoding="utf-8")
        _write_coverage_json(base_dir, dest / "base.json")
        _write_coverage_json(head_dir, dest / "head.json")

    (dest / "base-app.py").write_text(app_base, encoding="utf-8")
    (dest / "head-app.py").write_text(app_head, encoding="utf-8")
    (dest / "test_app.py").write_text(tests, encoding="utf-8")


def build_python_swapped_lines() -> None:
    """Identical aggregate counts (N/M -> N/M, 0.000 pp) hiding swapped covered lines."""
    dest = ROOT / "python-swapped-lines"
    if dest.exists():
        shutil.rmtree(dest)
    dest.mkdir(parents=True)

    app_base = """\
def classify(score):
    if score >= 80:
        return "pass"
    return "retry"


def normalize_tag(tag):
    cleaned = tag.strip().lower()
    return cleaned or "default"
"""
    app_head = """\
def classify(score):
    if score >= 80:
        return "pass"
    return "retry"


def normalize_tag(tag):
    raw = tag.strip()
    return raw.lower() or "default"
"""
    # Base tests hit "pass" branch (line 3) and leave "retry" (line 4) missed.
    test_base = """\
import unittest
from app import classify, normalize_tag


class AppTests(unittest.TestCase):
    def test_pass(self):
        self.assertEqual(classify(90), "pass")

    def test_tag(self):
        self.assertEqual(normalize_tag("  API "), "api")


if __name__ == "__main__":
    unittest.main()
"""
    # Head tests hit "retry" branch (line 4) and leave "pass" (line 3) missed;
    # normalize_tag still has the same covered/missed line totals (1 covered, 1 missed).
    test_head = """\
import unittest
from app import classify, normalize_tag


class AppTests(unittest.TestCase):
    def test_retry(self):
        self.assertEqual(classify(40), "retry")

    def test_tag(self):
        self.assertEqual(normalize_tag("  API "), "api")


if __name__ == "__main__":
    unittest.main()
"""

    with tempfile.TemporaryDirectory() as td:
        base_dir = Path(td) / "base"
        head_dir = Path(td) / "head"
        base_dir.mkdir()
        head_dir.mkdir()
        (base_dir / "app.py").write_text(app_base, encoding="utf-8")
        (base_dir / "test_app.py").write_text(test_base, encoding="utf-8")
        (head_dir / "app.py").write_text(app_head, encoding="utf-8")
        (head_dir / "test_app.py").write_text(test_head, encoding="utf-8")
        _write_coverage_json(base_dir, dest / "base.json")
        _write_coverage_json(head_dir, dest / "head.json")

    (dest / "head" / "app.py").parent.mkdir(parents=True, exist_ok=True)
    (dest / "head" / "app.py").write_text(app_head, encoding="utf-8")
    (dest / "base-app.py").write_text(app_base, encoding="utf-8")

    diff_lines = difflib.unified_diff(
        app_base.splitlines(keepends=True),
        app_head.splitlines(keepends=True),
        fromfile="a/app.py",
        tofile="b/app.py",
    )
    patch = "diff --git a/app.py b/app.py\n" + "".join(diff_lines)
    (dest / "diff.patch").write_text(patch, encoding="utf-8")


def build_go_shrink_jump() -> None:
    """Headline Go statement % jumps without new tests after removing an untested file."""
    dest = ROOT / "go-shrink-jump"
    if dest.exists():
        shutil.rmtree(dest)
    dest.mkdir(parents=True)

    go_mod = "module example.com/walkthrough\n\ngo 1.21\n"
    calc_go = """package walkthrough

func Add(a, b int) int {
\treturn a + b
}

func ClampPositive(n int) int {
\tif n < 0 {
\t\treturn 0
\t}
\treturn n
}
"""
    calc_test = """package walkthrough

import "testing"

func TestAdd(t *testing.T) {
\tif got := Add(2, 3); got != 5 {
\t\tt.Fatalf("got %d, want 5", got)
\t}
}
"""
    legacy_go = """package walkthrough

func LegacyFormat(name string, count int) string {
\tif name == "" {
\t\tname = "unknown"
\t}
\tif count <= 0 {
\t\treturn name + ": none"
\t}
\treturn name + ": active"
}
"""

    with tempfile.TemporaryDirectory() as td:
        mod_dir = Path(td)
        (mod_dir / "go.mod").write_text(go_mod, encoding="utf-8")
        (mod_dir / "calc.go").write_text(calc_go, encoding="utf-8")
        (mod_dir / "calc_test.go").write_text(calc_test, encoding="utf-8")
        (mod_dir / "legacy.go").write_text(legacy_go, encoding="utf-8")
        _run(["go", "test", "-coverprofile=base.out", "./..."], cwd=mod_dir)
        shutil.copy2(mod_dir / "base.out", dest / "base.out")

        (mod_dir / "legacy.go").unlink()
        _run(["go", "test", "-coverprofile=head.out", "./..."], cwd=mod_dir)
        shutil.copy2(mod_dir / "head.out", dest / "head.out")

    (dest / "calc.go").write_text(calc_go, encoding="utf-8")
    (dest / "calc_test.go").write_text(calc_test, encoding="utf-8")
    (dest / "legacy-removed-in-head.go").write_text(legacy_go, encoding="utf-8")


def main() -> None:
    try:
        import coverage  # type: ignore[import-not-found]  # noqa: F401
    except ImportError as exc:
        raise SystemExit(
            "coverage.py is required to regenerate fixtures. "
            "Install it in a virtualenv (`pip install coverage`) and rerun."
        ) from exc

    build_python_excluded_jump()
    build_python_swapped_lines()
    if shutil.which("go"):
        build_go_shrink_jump()
    else:
        print("note: go not found on PATH; skipped go-shrink-jump", file=sys.stderr)
    print("Generated walkthrough fixtures under", ROOT)


if __name__ == "__main__":
    main()
