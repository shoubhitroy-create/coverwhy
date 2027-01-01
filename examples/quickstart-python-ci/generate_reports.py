"""Generate authentic offline coverage.py JSON and pytest JUnit XML reports.

Runs real ``coverage`` and ``pytest`` inside isolated temporary copies of this
sample project (never mutating source files here) and writes saved reports plus
``PROVENANCE.json`` with exact toolchain versions, commands, exit codes, and
SHA-256 digests.

Usage (coverage.py and pytest must be installed in this Python environment):
    python3 generate_reports.py  # creates a new private temporary reports directory
    python3 generate_reports.py --out-dir ./new-quickstart-reports

Existing output paths are never overwritten or removed. The chosen parent
must already exist. A failed generation may leave its newly created directory.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import platform
import shutil
import stat
import subprocess
import sys
import tempfile
from pathlib import Path

HERE = Path(__file__).resolve().parent
SOURCE_FILES = (
    "pyproject.toml",
    "pricing.py",
    "shipping.py",
    "test_pricing.py",
    "test_shipping.py",
)

IMPROVED_TEST_SHIPPING = '''"""Expanded pytest tests for shipping.py (clean coverage improvement)."""

from __future__ import annotations

import pytest

from shipping import estimate_shipping, qualifies_for_free_shipping


def test_estimate_shipping_domestic_standard() -> None:
    assert estimate_shipping(400, "US-OR") == 600


def test_estimate_shipping_domestic_heavy_express_fragile() -> None:
    assert estimate_shipping(5_500, "US-CA", express=True, fragile=True) == 4_900


def test_estimate_shipping_eu_express() -> None:
    assert estimate_shipping(1_200, "EU", express=True) == 4_300


def test_estimate_shipping_validation() -> None:
    with pytest.raises(ValueError, match="positive"):
        estimate_shipping(0, "US-OR")
    with pytest.raises(ValueError, match="unsupported shipping region"):
        estimate_shipping(100, "XX")


def test_qualifies_for_free_shipping() -> None:
    assert qualifies_for_free_shipping(5_000, "US-OR") is True
    assert qualifies_for_free_shipping(4_999, "US-OR") is False
    assert qualifies_for_free_shipping(10_000, "EU") is True
    with pytest.raises(ValueError, match="non-negative"):
        qualifies_for_free_shipping(-1, "US-OR")
    with pytest.raises(ValueError, match="unsupported shipping region"):
        qualifies_for_free_shipping(100, "XX")
'''


def _build_runner_env() -> tuple[list[str], dict[str, str], dict[str, str]]:
    """Run both native tools in the invoking interpreter, and record that toolchain."""
    cov_cmd = [sys.executable, "-m", "coverage"]
    env = os.environ.copy()
    env["PYTHONDONTWRITEBYTECODE"] = "1"
    env["COVERAGE_FILE"] = ".coverage"
    try:
        cov_ver = subprocess.run(
            [*cov_cmd, "--version"], env=env, capture_output=True, text=True, check=True
        ).stdout.splitlines()[0].strip()
        pytest_ver = subprocess.run(
            [sys.executable, "-m", "pytest", "--version"],
            env=env, capture_output=True, text=True, check=True,
        ).stdout.splitlines()[0].strip()
    except (subprocess.CalledProcessError, IndexError) as exc:
        raise ValueError("Regeneration requires coverage.py and pytest in the invoking Python environment") from exc
    versions = {
        "python": platform.python_version(),
        "coverage": cov_ver,
        "pytest": pytest_ver,
        "platform": f"{platform.system()} {platform.machine()}",
    }
    return cov_cmd, env, versions


def _new_output(out_dir: Path) -> Path:
    """Refuse any existing leaf and symlink parent; do not follow the leaf."""
    if out_dir.is_symlink() or out_dir.exists():
        raise FileExistsError("Output directory must not already exist; choose a fresh path")
    parent = out_dir.parent
    info = parent.lstat()
    if (not stat.S_ISDIR(info.st_mode)
            or getattr(info, "st_file_attributes", 0) & getattr(stat, "FILE_ATTRIBUTE_REPARSE_POINT", 0)):
        raise ValueError("Output parent must be an existing non-symlink directory")
    return parent.resolve(strict=True) / out_dir.name


def _copy_sample(dest: Path) -> None:
    dest.mkdir(parents=True, exist_ok=True)
    for name in SOURCE_FILES:
        shutil.copy2(HERE / name, dest / name)


def _sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def _coverage_stats(json_path: Path) -> dict[str, object]:
    data = json.loads(json_path.read_text(encoding="utf-8"))
    totals = data["totals"]
    return {
        "files": sorted(data["files"].keys()),
        "covered_lines": totals["covered_lines"],
        "num_statements": totals["num_statements"],
        "percent_covered": round(totals["percent_covered"], 2),
        "covered_branches": totals.get("covered_branches"),
        "num_branches": totals.get("num_branches"),
    }


def _run_case(
    cov_cmd: list[str],
    env: dict[str, str],
    workdir: Path,
    *,
    pytest_args: list[str],
    source: str | None,
    out_cov: Path,
    out_junit: Path | None,
    expect_rc: int,
) -> dict[str, object]:
    run_cmd = [*cov_cmd, "run"]
    if source is not None:
        run_cmd.extend(["--source", source])
    run_cmd.extend(["-m", "pytest"])
    if out_junit is not None:
        out_junit.parent.mkdir(parents=True, exist_ok=True)
        run_cmd.extend([f"--junitxml={out_junit.name}"])
    run_cmd.extend(pytest_args)

    proc = subprocess.run(
        run_cmd,
        cwd=workdir,
        env=env,
        capture_output=True,
        text=True,
        check=False,
    )
    if proc.returncode != expect_rc:
        raise RuntimeError(
            f"Unexpected pytest exit {proc.returncode} (expected {expect_rc}) in {workdir.name}\n"
            f"CMD: {' '.join(run_cmd)}\nSTDOUT:\n{proc.stdout}\nSTDERR:\n{proc.stderr}"
        )

    out_cov.parent.mkdir(parents=True, exist_ok=True)
    cov_json_cmd = [*cov_cmd, "json", "-o", "coverage.json"]
    json_proc = subprocess.run(
        cov_json_cmd,
        cwd=workdir,
        env=env,
        capture_output=True,
        text=True,
        check=True,
    )
    _ = json_proc
    shutil.copy2(workdir / "coverage.json", out_cov)
    if out_junit is not None:
        shutil.copy2(workdir / out_junit.name, out_junit)

    result: dict[str, object] = {
        "command": " ".join(["coverage", *run_cmd[len(cov_cmd):]]),
        "native_exit_code": proc.returncode,
        "coverage": _coverage_stats(out_cov),
    }
    return result


def generate(out_dir: Path) -> dict[str, object]:
    out_dir = _new_output(out_dir)
    cov_cmd, env, versions = _build_runner_env()

    # Exclusive creation is the final claim: even if the selected leaf
    # appeared during version checks, never reuse, overwrite or remove it.
    out_dir.mkdir(mode=0o700, exist_ok=False)

    scenarios: dict[str, dict[str, object]] = {}

    with tempfile.TemporaryDirectory(prefix="coverwhy-quickstart-") as tmp:
        tmp_path = Path(tmp)

        # 1. Baseline: pricing.py + shipping.py with partial shipping tests.
        base_dir = tmp_path / "base"
        _copy_sample(base_dir)
        scenarios["base"] = {
            "description": "Full baseline (pricing.py + shipping.py) with partial shipping tests.",
            **_run_case(
                cov_cmd,
                env,
                base_dir,
                pytest_args=["test_pricing.py", "test_shipping.py"],
                source=None,
                out_cov=out_dir / "base" / "coverage.json",
                out_junit=out_dir / "base" / "junit.xml",
                expect_rc=0,
            ),
        }

        # 2. Clean improvement: same files, expanded shipping tests, higher coverage & passing tests.
        improved_dir = tmp_path / "head-improved"
        _copy_sample(improved_dir)
        (improved_dir / "test_shipping.py").write_text(IMPROVED_TEST_SHIPPING, encoding="utf-8")
        scenarios["head-improved"] = {
            "description": "Clean improvement: same scope, added shipping tests, higher covered lines and %.",
            **_run_case(
                cov_cmd,
                env,
                improved_dir,
                pytest_args=["test_pricing.py", "test_shipping.py"],
                source=None,
                out_cov=out_dir / "head-improved" / "coverage.json",
                out_junit=out_dir / "head-improved" / "junit.xml",
                expect_rc=0,
            ),
        }

        # 3. Scope-drop / denominator trap: only pricing.py measured; % jumps while covered lines drop.
        drop_dir = tmp_path / "head-scope-drop"
        _copy_sample(drop_dir)
        scenarios["head-scope-drop"] = {
            "description": "Changed-denominator trap: shipping.py omitted from coverage scope so % rises while covered lines fall.",
            **_run_case(
                cov_cmd,
                env,
                drop_dir,
                pytest_args=["test_pricing.py"],
                source="pricing",
                out_cov=out_dir / "head-scope-drop" / "coverage.json",
                out_junit=out_dir / "head-scope-drop" / "junit.xml",
                expect_rc=0,
            ),
        }

        # 4. Real regression: subtle SAVE10 bug fails pytest while coverage % stays higher than base.
        reg_dir = tmp_path / "head-regression"
        _copy_sample(reg_dir)
        (reg_dir / "test_shipping.py").write_text(IMPROVED_TEST_SHIPPING, encoding="utf-8")
        pricing_src = (reg_dir / "pricing.py").read_text(encoding="utf-8")
        buggy = pricing_src.replace("discount = subtotal_cents // 10", "discount = subtotal_cents // 8", 1)
        if buggy == pricing_src:
            raise RuntimeError("Failed to inject SAVE10 regression in temp copy")
        (reg_dir / "pricing.py").write_text(buggy, encoding="utf-8")
        scenarios["head-regression"] = {
            "description": "Real regression: SAVE10 bug causes pytest failure (exit 1) while coverage % rises above base.",
            **_run_case(
                cov_cmd,
                env,
                reg_dir,
                pytest_args=["test_pricing.py", "test_shipping.py"],
                source=None,
                out_cov=out_dir / "head-regression" / "coverage.json",
                out_junit=out_dir / "head-regression" / "junit.xml",
                expect_rc=1,
            ),
        }

        # 5. Sharded runs: base has both shards; missing-shard omits shard-shipping.json.
        shard_p_dir = tmp_path / "shard-pricing"
        _copy_sample(shard_p_dir)
        shard_p = _run_case(
            cov_cmd,
            env,
            shard_p_dir,
            pytest_args=["test_pricing.py"],
            source="pricing",
            out_cov=out_dir / "shards-base" / "shard-pricing.json",
            out_junit=None,
            expect_rc=0,
        )

        shard_s_dir = tmp_path / "shard-shipping"
        _copy_sample(shard_s_dir)
        shard_s = _run_case(
            cov_cmd,
            env,
            shard_s_dir,
            pytest_args=["test_shipping.py"],
            source="shipping",
            out_cov=out_dir / "shards-base" / "shard-shipping.json",
            out_junit=None,
            expect_rc=0,
        )

        (out_dir / "shards-missing").mkdir(parents=True, exist_ok=True)
        shutil.copy2(
            out_dir / "shards-base" / "shard-pricing.json",
            out_dir / "shards-missing" / "shard-pricing.json",
        )

        scenarios["shards-base"] = {
            "description": "Two separate CI shards (pricing + shipping).",
            "shard-pricing": shard_p,
            "shard-shipping": shard_s,
        }
        scenarios["shards-missing"] = {
            "description": "Missing-shard trap: shard-shipping.json was skipped or failed to upload.",
            "present_shards": ["shard-pricing.json"],
            "missing_shards": ["shard-shipping.json"],
        }

    digests: dict[str, str] = {}
    for file_path in sorted(out_dir.rglob("*")):
        if file_path.is_file() and file_path.name != "PROVENANCE.json":
            rel = file_path.relative_to(out_dir).as_posix()
            digests[rel] = _sha256(file_path)

    provenance: dict[str, object] = {
        "schema_version": 1,
        "provenance": "native",
        "generator": "examples/quickstart-python-ci/generate_reports.py",
        "toolchain": versions,
        "scenarios": scenarios,
        "sha256": digests,
    }
    (out_dir / "PROVENANCE.json").write_text(
        json.dumps(provenance, indent=2, sort_keys=True) + "\n",
        encoding="utf-8",
    )
    return provenance


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--out-dir",
        type=Path,
        help="New output directory (must not exist; default: fresh private temporary directory)",
    )
    args = parser.parse_args()
    try:
        out_dir = args.out_dir if args.out_dir is not None else Path(tempfile.mkdtemp(prefix="coverwhy-quickstart-reports-")) / "reports"
        provenance = generate(out_dir)
    except (OSError, ValueError) as exc:
        parser.error(str(exc))
    print(f"Generated native reports in {out_dir.resolve()}")
    for name in ("base", "head-improved", "head-scope-drop", "head-regression"):
        info = provenance["scenarios"][name]  # type: ignore[index]
        cov = info["coverage"]
        print(
            f"  {name:16s} rc={info['native_exit_code']} "
            f"files={cov['files']} "
            f"lines={cov['covered_lines']}/{cov['num_statements']} "
            f"({cov['percent_covered']}%)"
        )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
