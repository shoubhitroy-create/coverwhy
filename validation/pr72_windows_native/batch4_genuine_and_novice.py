"""Batch 4: Genuine Local Producer & First-Time Developer / Novice Workflows on PR #72.

Reuses genuine local producer artifacts (coverage.py JSON, pytest JUnit XML + CI log,
Ruff SARIF, uv.lock, Git diff patch) and generates genuine local Python CSV + SQLite
PRAGMA artifacts, then runs 12 end-to-end workflows + novice counterexamples against
`python -m coverwhy_platform`.
"""
from __future__ import annotations

import csv
import json
import os
import shutil
import sqlite3
import subprocess
import sys
import tempfile
import time
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[2]
RESULTS_DIR = Path(__file__).resolve().parent / "results"
GENUINE_SRC = REPO_ROOT.parent / "coverwhy-pr69" / "validation" / "product_platform_windows_ux" / "fixtures" / "genuine"
GENUINE_LOCAL = Path(__file__).resolve().parent / "fixtures" / "genuine"


def run_plat(args: list[str], cwd: Path = REPO_ROOT, timeout: int = 30) -> tuple[int, str, str, int]:
    env = os.environ.copy()
    env["PYTHONUTF8"] = "1"
    t0 = time.perf_counter()
    p = subprocess.run(
        [sys.executable, "-m", "coverwhy_platform", *args],
        cwd=cwd,
        env=env,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=timeout,
    )
    return p.returncode, p.stdout, p.stderr, int((time.perf_counter() - t0) * 1000)


def ensure_genuine_fixtures() -> None:
    GENUINE_LOCAL.mkdir(parents=True, exist_ok=True)
    if GENUINE_SRC.exists():
        for f in GENUINE_SRC.iterdir():
            if f.is_file() and not (GENUINE_LOCAL / f.name).exists():
                shutil.copyfile(f, GENUINE_LOCAL / f.name)

    # Genuine Python csv.writer before/after data files (with row change & duplicate key)
    before_csv = GENUINE_LOCAL / "orders-before.csv"
    after_csv = GENUINE_LOCAL / "orders-after.csv"
    schema_csv = GENUINE_LOCAL / "orders-schema.json"
    with before_csv.open("w", encoding="utf-8", newline="") as fh:
        w = csv.writer(fh)
        w.writerow(["order_id", "amount", "currency"])
        w.writerow(["101", "250", "INR"])
        w.writerow(["102", "500", "INR"])
        w.writerow(["103", "750", "USD"])
    with after_csv.open("w", encoding="utf-8", newline="") as fh:
        w = csv.writer(fh)
        w.writerow(["order_id", "amount", "currency"])
        w.writerow(["101", "250", "INR"])
        w.writerow(["102", "600", "INR"])
        w.writerow(["102", "600", "INR"])  # duplicate key regression
        w.writerow(["104", "900", "USD"])
    schema_csv.write_text(
        json.dumps(
            {
                "columns": [
                    {"name": "order_id", "type": "string", "required": True},
                    {"name": "amount", "type": "integer", "required": True, "min": "0", "max": "10000"},
                    {"name": "currency", "type": "string", "required": True},
                ],
                "primary_key": ["order_id"],
            },
            indent=2,
        )
        + "\n",
        encoding="utf-8",
    )

    # Genuine SQLite PRAGMA table_info schema exports (before/after column drop)
    def export_sqlite_schema(ddl: str, out_json: Path) -> None:
        con = sqlite3.connect(":memory:")
        try:
            con.executescript(ddl)
            cols = [
                {"name": r[1], "type": r[2], "notnull": bool(r[3]), "pk": bool(r[5])}
                for r in con.execute("PRAGMA table_info(orders)").fetchall()
            ]
        finally:
            con.close()
        out_json.write_text(
            json.dumps({"schema_version": 1, "engine": "sqlite", "tables": {"orders": {"columns": cols}}}, indent=2) + "\n",
            encoding="utf-8",
        )

    export_sqlite_schema(
        "CREATE TABLE orders (id INTEGER PRIMARY KEY, total INTEGER NOT NULL, note TEXT);",
        GENUINE_LOCAL / "sqlite-schema-before.json",
    )
    export_sqlite_schema(
        "CREATE TABLE orders (id INTEGER PRIMARY KEY, total INTEGER NOT NULL);",
        GENUINE_LOCAL / "sqlite-schema-after.json",
    )


def main() -> int:
    RESULTS_DIR.mkdir(parents=True, exist_ok=True)
    ensure_genuine_fixtures()
    work = Path(tempfile.mkdtemp(prefix="cw_pr72_b4_"))
    checks: list[dict] = []

    def rec(cid: str, title: str, provenance: str, rc: int, ms: int, passed: bool, summary: str, steps: int = 1) -> None:
        checks.append(
            {
                "id": cid,
                "title": title,
                "provenance": provenance,
                "steps_to_verdict": steps,
                "exit_code": rc,
                "duration_ms": ms,
                "status": "PASS" if passed else "FAIL",
                "summary": summary,
            }
        )
        print(f"[{'PASS' if passed else 'FAIL'}] {cid} ({ms} ms, {steps} step): {title} -> {summary}", flush=True)

    try:
        # 1. Misleading coverage increase (genuine coverage.py JSON)
        rc, out, err, ms = run_plat(
            ["coverage", str(GENUINE_LOCAL / "base-coverage.json"), str(GENUINE_LOCAL / "head-coverage.json"), "--explain", "--json"]
        )
        d = json.loads(out) if rc == 0 else {}
        cov_ok = rc == 0 and d.get("delta_pp", 0) > 0 and d.get("diagnosis", {}).get("severity") in ("caution", "warning")
        rec(
            "WF-01",
            "Misleading coverage jump (removing uncovered module)",
            "Genuine coverage.py JSON",
            rc,
            ms,
            cov_ok,
            f"delta_pp=+{d.get('delta_pp')}, diag={d.get('diagnosis', {}).get('severity')}: {d.get('diagnosis', {}).get('headline', err[:100])}",
        )

        # 2. Failed test diagnosis (genuine pytest JUnit XML)
        rc, out, err, ms = run_plat(
            ["tests", str(GENUINE_LOCAL / "base-junit.xml"), str(GENUINE_LOCAL / "head-junit.xml"), "--json"]
        )
        d = json.loads(out) if rc == 0 else {}
        test_ok = (
            rc == 0
            and d.get("change_counts", {}).get("regression") == 1
            and d.get("changes", [{}])[0].get("identity", {}).get("name") == "test_discount"
        )
        rec(
            "WF-02",
            "Newly failing test regression (pytest JUnit XML)",
            "Genuine pytest JUnit XML",
            rc,
            ms,
            test_ok,
            f"regression={d.get('change_counts', {}).get('regression')}, test={d.get('changes', [{}])[0].get('identity', {}).get('name')}, advisory_exit={rc}",
        )

        # 3. CI failure explanation (genuine pytest CI log)
        rc, out, err, ms = run_plat(["ci", str(GENUINE_LOCAL / "head-pytest-ci.log"), "--json"])
        d = json.loads(out) if rc == 0 else {}
        groups = d.get("diagnostic_groups", [])
        ci_ok = (
            rc == 0
            and d.get("kind") == "coverwhy-ci-doctor"
            and len(groups) == 1
            and groups[0].get("signature") == "pytest.failed"
            and d.get("overview", {}).get("verdict") == "inconclusive"
        )
        rec(
            "WF-03",
            "One-shot CI failure log explanation",
            "Genuine pytest stdout/stderr log",
            rc,
            ms,
            ci_ok,
            f"signature={groups[0].get('signature') if groups else None}, verdict={d.get('overview', {}).get('verdict')}",
        )

        # 4. Dirty-baseline Ruff lint regression (genuine Ruff SARIF)
        rc, out, err, ms = run_plat(
            [
                "diagnostics",
                "quality",
                "--format",
                "sarif",
                "--show-paths",
                "--show-rules",
                "--confirm-comparable",
                "--json",
                str(GENUINE_LOCAL / "base-ruff.sarif.json"),
                str(GENUINE_LOCAL / "head-ruff.sarif.json"),
            ]
        )
        d = json.loads(out) if rc == 0 else {}
        ruff_ok = rc == 0 and d.get("counts", {}).get("only_in_candidate", 0) == 1
        rec(
            "WF-04",
            "Dirty-baseline Ruff lint regression (F401 base + new F841)",
            "Genuine Ruff SARIF",
            rc,
            ms,
            ruff_ok,
            f"same={d.get('counts', {}).get('same_at_location')}, only_in_candidate={d.get('counts', {}).get('only_in_candidate')}",
        )

        # 5. Hidden dependency downgrade (genuine uv.lock: packaging 24.2 -> 24.1)
        rc, out, err, ms = run_plat(
            [
                "diagnostics",
                "lock-integrity",
                "uv-compare",
                "--json",
                str(GENUINE_LOCAL / "base.uv.lock"),
                str(GENUINE_LOCAL / "head.uv.lock"),
            ]
        )
        d = json.loads(out) if rc == 0 else {}
        chg = [c for c in d.get("changes", []) if c.get("status") == "unique_name_identity_changed"]
        uv_ok = (
            rc == 0
            and len(chg) == 1
            and chg[0]["base"]["numeric_version"] == "24.2"
            and chg[0]["candidate"]["numeric_version"] == "24.1"
        )
        rec(
            "WF-05",
            "Hidden dependency downgrade (uv.lock packaging 24.2 -> 24.1)",
            "Genuine uv lock",
            rc,
            ms,
            uv_ok,
            f"changed={len(chg)}, versions={chg[0]['base']['numeric_version']}->{chg[0]['candidate']['numeric_version']}" if chg else err[:120],
        )

        # 6. Git patch context (genuine git diff)
        rc, out, err, ms = run_plat(
            ["diagnostics", "changes", "summarize", "--json", str(GENUINE_LOCAL / "changes.patch")]
        )
        d = json.loads(out) if rc == 0 else {}
        git_ok = rc == 0 and bool(d)
        rec(
            "WF-06",
            "Git unified diff context inspection",
            "Genuine git diff",
            rc,
            ms,
            git_ok,
            f"files={d.get('summary', {}).get('files', d.get('file_count'))}, status={d.get('status', 'ok')}" if git_ok else err.strip()[:140],
        )

        # 7. Doctor: novice empty directory ("no report")
        empty_dir = work / "empty_project"
        empty_dir.mkdir()
        rc, out, err, ms = run_plat(["doctor", str(empty_dir), "--json"])
        d = json.loads(out) if rc == 0 else {}
        rec(
            "NOV-01",
            "Novice: doctor on empty workspace (no reports)",
            "Genuine empty folder",
            rc,
            ms,
            rc == 0 and d.get("status") == "missing" and len(d.get("next_steps", [])) >= 1,
            f"status={d.get('status')}, next_steps={len(d.get('next_steps', []))}",
        )

        # 8. Doctor: single current report (missing baseline)
        rc, out, err, ms = run_plat(["doctor", "--file", str(GENUINE_LOCAL / "head-coverage.json"), "--json"])
        d = json.loads(out) if rc == 0 else {}
        rec(
            "NOV-02",
            "Novice: doctor on single current report (missing baseline)",
            "Genuine coverage.py JSON",
            rc,
            ms,
            rc == 0 and d.get("mode") == "file" and d.get("status") == "current",
            f"mode={d.get('mode')}, status={d.get('status')}",
        )

        # 9. Doctor: incompatible formats (coverage.py JSON vs JUnit XML)
        rc, out, err, ms = run_plat(
            ["doctor", "--compare", str(GENUINE_LOCAL / "base-coverage.json"), str(GENUINE_LOCAL / "head-junit.xml"), "--json"]
        )
        d = json.loads(out) if out.strip().startswith("{") else {}
        rec(
            "NOV-03",
            "Novice: incompatible report formats rejected safely",
            "Genuine coverage.py JSON vs JUnit XML",
            rc,
            ms,
            rc == 2 and "different formats" in d.get("headline", "").lower(),
            f"exit={rc}, headline={d.get('headline', (out or err).strip()[:120])}",
        )

        # 10. PR Health: explicit expected-but-missing evidence (never presented as pass)
        cov_json_file = work / "cov_report.json"
        rc_c, out_c, _, _ = run_plat(
            ["coverage", str(GENUINE_LOCAL / "base-coverage.json"), str(GENUINE_LOCAL / "head-coverage.json"), "--explain", "--json"]
        )
        cov_json_file.write_text(out_c, encoding="utf-8")
        rc, out, err, ms = run_plat(
            ["pr-health", "--expect", "coverage", "--expect", "tests", "--report", "coverage", str(cov_json_file), "--json"]
        )
        d = json.loads(out) if rc == 0 else {}
        rows = d.get("rows", [])
        missing_rows = [r for r in rows if r.get("status") == "missing"]
        rec(
            "NOV-04",
            "PR health: expected tests missing (never presented as pass)",
            "Genuine coverage report + missing expected tests",
            rc,
            ms,
            rc == 0 and len(missing_rows) == 1 and d.get("advisory_only") is True,
            f"rows={len(rows)}, missing={len(missing_rows)}, advisory_only={d.get('advisory_only')}",
        )

        # 11. Genuine CSV data quality diff (duplicate key & value drift)
        rc, out, err, ms = run_plat(
            [
                "runtime",
                "data",
                str(GENUINE_LOCAL / "orders-before.csv"),
                str(GENUINE_LOCAL / "orders-after.csv"),
                "--schema",
                str(GENUINE_LOCAL / "orders-schema.json"),
                "--json",
            ]
        )
        d = json.loads(out) if rc == 0 else {}
        rec(
            "WF-07",
            "Data quality CSV diff (duplicate key & changed row)",
            "Genuine Python csv.writer",
            rc,
            ms,
            rc == 0 and bool(d),
            f"exit={rc}, duplicate_keys={d.get('candidate', {}).get('duplicate_key_groups')}, matched_changed={d.get('comparison', {}).get('matched_records_changed')}"
            if rc == 0
            else err.strip()[:160],
        )

        # 12. Deliberate counterexample: wrong/corrupt file rejected with exit 2
        bad_file = work / "corrupt.json"
        bad_file.write_text("{not valid json", encoding="utf-8")
        rc, out, err, ms = run_plat(["coverage", str(bad_file), str(GENUINE_LOCAL / "head-coverage.json")])
        rec(
            "NOV-05",
            "Novice: malformed JSON coverage report cleanly rejected",
            "Synthetic corrupt file",
            rc,
            ms,
            rc == 2 and "Traceback" not in err,
            f"exit={rc}, stderr_tail={err.strip().splitlines()[-1] if err.strip() else ''}",
        )

    finally:
        shutil.rmtree(work, ignore_errors=True)

    out_path = RESULTS_DIR / "batch4_genuine_and_novice.json"
    out_path.write_text(
        json.dumps(
            {
                "candidate_sha": "8a2ed91a3e4dd0d042b447a6d9e122b21bf40f9a",
                "candidate_tree": "91a857dabe06faf34439926dc9fe4c2e0be532ec",
                "python_version": sys.version.split()[0],
                "passed": sum(1 for c in checks if c["status"] == "PASS"),
                "total": len(checks),
                "checks": checks,
            },
            indent=2,
        )
        + "\n",
        encoding="utf-8",
    )
    print(f"Saved {out_path}")
    return 0 if all(c["status"] == "PASS" for c in checks) else 1


if __name__ == "__main__":
    raise SystemExit(main())
