"""Batch 1: Native Windows uv installation (default hardlink & copy) on PR #72."""
from __future__ import annotations

import json
import os
import shutil
import subprocess
import tempfile
import time
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[2]
RESULTS = Path(__file__).resolve().parent / "results"
WHEEL = Path(os.environ["TEMP"]) / "cw-pr72-dist" / "coverwhy-0.8.0rc1-py3-none-any.whl"
PY312 = Path(os.environ["USERPROFILE"]) / ".local" / "bin" / "python3.12.exe"
PY313 = Path(os.environ["USERPROFILE"]) / ".local" / "bin" / "python3.13.exe"
UV = shutil.which("uv") or str(Path(os.environ["USERPROFILE"]) / ".local" / "bin" / "uv.exe")


def run(cmd: list[str], cwd: Path, timeout: int = 45) -> tuple[int, str, str, int]:
    env = os.environ.copy()
    env.pop("PYTHONPATH", None)
    env["PYTHONUTF8"] = "1"
    t0 = time.perf_counter()
    p = subprocess.run(cmd, cwd=cwd, env=env, capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=timeout)
    return p.returncode, p.stdout, p.stderr, int((time.perf_counter() - t0) * 1000)


def check_env(work: Path, ext: Path, label: str, py: Path, link_mode: str | None) -> dict:
    vdir = work / label
    run([UV, "venv", "--python", str(py), str(vdir)], cwd=ext)
    vpy = vdir / "Scripts" / "python.exe"
    icmd = [UV, "pip", "install", "--python", str(vpy), "--no-deps", "--no-index"]
    if link_mode:
        icmd.append(f"--link-mode={link_mode}")
    icmd.append(str(WHEEL))
    rc_i, _, err_i, ms_i = run(icmd, cwd=ext)
    asset = vdir / "Lib" / "site-packages" / "coverwhy_preview_assets" / "workspace-kits" / "python" / "base" / "coverage.json"
    nlink = os.stat(asset).st_nlink if asset.exists() else -1

    scripts = vdir / "Scripts"
    rc_d, out_d, err_d, ms_d = run([str(scripts / "coverwhy-platform.exe"), "demo"], cwd=ext)
    rc_c, out_c, _, ms_c = run([str(scripts / "coverwhy-platform.exe"), "catalog", "--json"], cwd=ext)
    rc_w, out_w, _, ms_w = run([str(scripts / "coverwhy-platform.exe"), "workbench"], cwd=ext)
    rc_v, out_v, _, _ = run([str(scripts / "coverwhy.exe"), "--version"], cwd=ext)
    rc_t, _, _, _ = run([str(scripts / "coverwhy-tests.exe"), "--help"], cwd=ext)
    rc_b, _, _, _ = run([str(scripts / "coverwhy-baseline.exe"), "--help"], cwd=ext)

    # Also test hardlink guard on an explicit user hardlinked file in workspace scan
    hl_dir = work / f"hl_guard_{label}"
    hl_dir.mkdir(exist_ok=True)
    src_f = work / f"hl_orig_{label}.out"
    src_f.write_text("mode: set\napp/a.go:1.1,2.1 1 1\n", encoding="utf-8")
    os.link(src_f, hl_dir / "coverage.out")
    rc_hl, out_hl, err_hl, _ = run([str(scripts / "coverwhy-platform.exe"), "workspace", "scan", str(hl_dir)], cwd=ext)

    res = {
        "label": label,
        "python": py.name,
        "link_mode": link_mode or "default(hardlink)",
        "install_rc": rc_i,
        "install_ms": ms_i,
        "bundled_asset_st_nlink": nlink,
        "demo_rc": rc_d,
        "demo_ms": ms_d,
        "demo_has_all_4_examples": "Example 4:" in out_d,
        "demo_skipped_link_msg": "Skipped entries: link or special file" in out_d,
        "demo_stderr": err_d.strip()[:240],
        "catalog_rc": rc_c,
        "workbench_rc": rc_w,
        "workbench_uri": out_w.strip(),
        "legacy_scripts_ok": (rc_v == 0 and rc_t == 0 and rc_b == 0),
        "version": out_v.strip(),
        "user_hardlink_guard_preserved": ("link or special file" in out_hl or "Found 0 usable report" in out_hl),
        "user_hardlink_scan_rc": rc_hl,
    }
    print(json.dumps(res, indent=2), flush=True)
    return res


def main() -> int:
    import argparse
    parser = argparse.ArgumentParser()
    parser.add_argument("--only", choices=("uv_default_py313", "uv_default_py312", "uv_copy_py313"), default=None)
    args = parser.parse_args()

    RESULTS.mkdir(parents=True, exist_ok=True)
    out_path = RESULTS / "batch1_uv_install.json"
    existing = {}
    if out_path.exists():
        data = json.loads(out_path.read_text(encoding="utf-8"))
        for row in data.get("checks", []):
            existing[row["label"]] = row

    targets = [
        ("uv_default_py313", PY313, None),
        ("uv_default_py312", PY312, None),
        ("uv_copy_py313", PY313, "copy"),
    ]
    if args.only:
        targets = [t for t in targets if t[0] == args.only]

    work = Path(tempfile.mkdtemp(prefix="cw_pr72_uv_"))
    ext = work / "ext_cwd"
    ext.mkdir()
    try:
        for label, py, lm in targets:
            existing[label] = check_env(work, ext, label, py, lm)
    finally:
        shutil.rmtree(work, ignore_errors=True)

    out_path.write_text(
        json.dumps(
            {
                "candidate_sha": "8a2ed91a3e4dd0d042b447a6d9e122b21bf40f9a",
                "candidate_tree": "91a857dabe06faf34439926dc9fe4c2e0be532ec",
                "wheel_sha256": "033d3e57c0d0dc54ad117606422a0cb34b3181903cb25f04854fc05215b4fa75",
                "checks": list(existing.values()),
            },
            indent=2,
        )
        + "\n",
        encoding="utf-8",
    )
    print(f"Saved {out_path}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
