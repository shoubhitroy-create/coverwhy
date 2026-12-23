"""Reproducible real-world integration validation suite for CoverWhy.

Runs against read-only clones of active public Go and Python repositories
inside a new private run directory. Never modifies
upstream repositories or posts anything externally.
"""
import argparse
import importlib.util
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import time
from fractions import Fraction
from pathlib import Path

GO_REPOS = [
    ("pflag", "https://github.com/spf13/pflag", "BSD-3-Clause", "e062cfe08ba7bf3cbd5885707f88216b91df9017"),
    ("gjson", "https://github.com/tidwall/gjson", "MIT", "3a3364cd0856c1f81f8953ee676d74c58d33d7d1"),
    ("testify", "https://github.com/stretchr/testify", "MIT", "87a7b9d57689f6579db2da795ab8deeab29cb724"),
]

PY_REPOS = [
    ("pluggy", "https://github.com/pytest-dev/pluggy", "MIT", "0484f3b0ac17c056a1ddcb0edf1cde924146b63f", "src/pluggy", []),
    ("platformdirs", "https://github.com/tox-dev/platformdirs", "MIT", "17cc55352f7b0392be5ef000e87e70afb51692fb", "src/platformdirs", ["pytest-mock", "appdirs"]),
    ("markupsafe", "https://github.com/pallets/markupsafe", "BSD-3-Clause", "4e111271b1494995708a9e878a10829b5e10c7ba", "src/markupsafe", []),
]

COVERWHY_URL = "https://github.com/shoubhitroy-create/coverwhy"
COVERWHY_SHA = "246fec2287dd85f38ba59527ef6613e1137cc4d9"  # v0.4.0


def run(cmd, *, cwd=None, env=None, check=True):
    return subprocess.run(cmd, cwd=cwd, env=env, check=check, capture_output=True, text=True)


def independent_go_totals(path):
    """Independent deduplicated Go block counter using exact Fraction arithmetic."""
    lines = Path(path).read_text(encoding="utf-8-sig").splitlines()
    assert lines[0].strip() in {"mode: set", "mode: count", "mode: atomic"}
    blocks = {}
    for line in lines[1:]:
        loc_part, size_s, hits_s = line.rsplit(" ", 2)
        size, hits = int(size_s), int(hits_s)
        old = blocks.get(loc_part)
        if old is None:
            blocks[loc_part] = (size, hits > 0)
        else:
            assert old[0] == size
            blocks[loc_part] = (size, old[1] or hits > 0)
    cov = sum(s for s, h in blocks.values() if h)
    tot = sum(s for s, _ in blocks.values())
    return cov, tot, len(blocks)


def independent_py_totals(path):
    """Independent coverage.py JSON line counter using exact Fraction arithmetic."""
    data = json.loads(Path(path).read_text(encoding="utf-8-sig"))
    cov = 0
    tot = 0
    excl = 0
    for entry in data["files"].values():
        c = len(set(entry["executed_lines"]))
        m = len(set(entry["missing_lines"]))
        e = len(set(entry.get("excluded_lines", [])))
        cov += c
        tot += c + m
        excl += e
    return cov, tot, excl, data.get("totals", {})


def native_go_pct(profile_path, mod_dir):
    out = run(["go", "tool", "cover", f"-func={profile_path}"], cwd=mod_dir).stdout
    for line in reversed(out.splitlines()):
        if line.startswith("total:"):
            return line.split()[-1]
    raise RuntimeError("missing total line in go tool cover")


def new_run_directory(parent):
    if parent is not None:
        parent = parent.resolve()
        parent.mkdir(parents=True, exist_ok=True)
    # Never reuse or delete caller-owned directories or cached checkouts.
    return Path(tempfile.mkdtemp(prefix="coverwhy-run-", dir=parent)).resolve()


def ensure_repo(repos_dir, name, url, pinned_sha):
    dest = repos_dir / name
    if dest.exists():
        raise ValueError(f"refusing to reuse existing checkout: {dest}")
    run(["git", "clone", "--no-checkout", "--depth=1", f"{url}.git", str(dest)])
    if run(["git", "rev-parse", "HEAD"], cwd=dest).stdout.strip() != pinned_sha:
        run(["git", "fetch", "--depth=1", "origin", pinned_sha], cwd=dest)
    run(["git", "checkout", "--detach", pinned_sha], cwd=dest)
    sha = run(["git", "rev-parse", "HEAD"], cwd=dest).stdout.strip()
    if sha != pinned_sha:
        raise ValueError(f"{name}: expected {pinned_sha}, got {sha}")
    return dest, sha


def copy_worktree(src, dst):
    shutil.copytree(src, dst, symlinks=True)


def run_go_tests(mod_dir, profile_path):
    run(["go", "test", f"-coverprofile={profile_path}", "./..."], cwd=mod_dir)
    return independent_go_totals(profile_path), native_go_pct(profile_path, mod_dir)


def run_py_tests(work_dir, venv_py, rcfile, out_json, branch=False):
    cov_cmd = [str(venv_py), "-m", "coverage"]
    run(cov_cmd + ["erase", f"--rcfile={rcfile}"], cwd=work_dir)
    cmd = cov_cmd + ["run", f"--rcfile={rcfile}"]
    if branch:
        cmd.append("--branch")
    cmd += ["-m", "pytest", "-q"]
    run(cmd, cwd=work_dir)
    run(cov_cmd + ["json", f"--rcfile={rcfile}", "-o", str(out_json)], cwd=work_dir)
    return independent_py_totals(out_json)


def prepare_py_venv(venv_dir, work_dir, extra_deps):
    if not venv_dir.exists():
        run([sys.executable, "-m", "venv", str(venv_dir)])
    pip = venv_dir / "bin" / "pip"
    run([str(pip), "install", "--quiet", "coverage==7.18.0", "pytest"] + extra_deps)
    # Editable install so coverage maps directly to src/
    res = run([str(pip), "install", "--quiet", "--no-build-isolation", "--no-deps", "-e", str(work_dir)], check=False)
    if res.returncode != 0:
        run([str(pip), "install", "--quiet", "--no-deps", "-e", str(work_dir)])
    return venv_dir / "bin" / "python"


def coverwhy_command(venv_dir):
    # Execute the installed console script but ignore the caller's Python environment.
    return [str(venv_dir / "bin" / "python"), "-I", str(venv_dir / "bin" / "coverwhy")]


def validate_rename(result, expected, old_name, new_name):
    if result.returncode != 1:
        raise ValueError(f"strict rename: expected exit 1, got {result.returncode}")
    report = json.loads(result.stdout)
    changes = {(row["file"], row["scope"]) for row in report["files"]}
    if not (report["before"] == report["after"] == list(expected)
            and report["delta_pp"] == 0 and report["scope_changed"] is True
            and changes == {(old_name, "base-only"), (new_name, "head-only")}):
        raise ValueError(f"rename was not reported as a scope-only change: {changes}")
    return report


def validate_action_outputs(outputs_path, summary_path, before, after, changed, unit):
    def pct(counts):
        return f"{float(100 * Fraction(*counts)):.2f}"

    expected = {
        "before_pct": pct(before) if before is not None else "",
        "after_pct": pct(after),
        "delta": str(float(100 * (Fraction(*after) - Fraction(*before)))) if before is not None else "",
        "changed": str(changed).lower(),
        "threshold_failed": "false",
    }
    outputs = dict(line.split("=", 1) for line in outputs_path.read_text(encoding="utf-8").splitlines())
    summary = summary_path.read_text(encoding="utf-8").splitlines()
    if any(outputs.get(key) != value for key, value in expected.items()):
        raise ValueError(f"wrong Action outputs: expected {expected}, got {outputs}")
    def count_line(label, counts):
        return f"- {label} {counts[0]}/{counts[1]} {unit} ({pct(counts)}%)"

    if before is None:
        heading = f"## CoverWhy · {pct(after)}% coverage"
        count_lines = [count_line("Total", after)]
    else:
        heading = f"## CoverWhy · {float(expected['delta']):+.3f} percentage points"
        count_lines = [count_line("Base", before), count_line("Head", after)]
    if not summary or summary[0] != heading or any(line not in summary for line in count_lines):
        raise ValueError(f"wrong Action summary: expected {heading!r} and {count_lines}")
    return outputs


def check_benchmark_output(stdout, in_process, before, after, changed_files, changed_packages):
    delta = float(100 * (Fraction(*after) - Fraction(*before)))
    for label, result in (("CLI", json.loads(stdout)), ("API", in_process)):
        if (result["before"] != before or result["after"] != after or result["delta_pp"] != delta
                or result["scope_changed"] is not False or len(result["files"]) != changed_files
                or len(result["packages"]) != changed_packages):
            raise ValueError(f"wrong {label} benchmark result: expected {before} -> {after}, "
                             f"{delta:+} pp, {changed_files} files and {changed_packages} packages")


def validate_benchmarks(cv, coverwhy_repo, tmp_dir):
    import resource  # Optional suite: Linux/macOS only.
    spec = importlib.util.spec_from_file_location("benchmark_coverwhy", coverwhy_repo / "coverwhy.py")
    coverwhy = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(coverwhy)

    results = {}

    # Large Go report: 5,000 files x 20 blocks = 100,000 blocks
    go_base = tmp_dir / "large_go_base.out"
    go_head = tmp_dir / "large_go_head.out"
    lines_b = ["mode: count"]
    lines_h = ["mode: count"]
    for i in range(5000):
        pkg = f"github.com/example/big/pkg{i // 20:03d}"
        fname = f"{pkg}/file_{i:04d}.go"
        for b in range(20):
            line_no = b * 5 + 1
            hit_b = 1 if (b % 3 != 0) else 0
            hit_h = 1 if (b % 3 != 0 or (i % 10 == 0 and b == 0)) else 0
            lines_b.append(f"{fname}:{line_no}.1,{line_no + 3}.2 3 {hit_b}")
            lines_h.append(f"{fname}:{line_no}.1,{line_no + 3}.2 3 {hit_h}")
    go_base.write_text("\n".join(lines_b) + "\n", encoding="utf-8")
    go_head.write_text("\n".join(lines_h) + "\n", encoding="utf-8")

    t0 = time.perf_counter()
    p_b = coverwhy.read_profile(go_base)
    p_h = coverwhy.read_profile(go_head)
    t_parse = time.perf_counter() - t0
    t1 = time.perf_counter()
    rep = coverwhy.compare(p_b, p_h, by_package=True)
    t_cmp = time.perf_counter() - t1
    t2 = time.perf_counter()
    html_text = coverwhy.render_html(rep)
    t_html = time.perf_counter() - t2
    t3 = time.perf_counter()
    cli = run([*cv, str(go_base), str(go_head), "--by-package", "--json"])
    t_cli = time.perf_counter() - t3
    check_benchmark_output(cli.stdout, rep, [195000, 300000], [196500, 300000], 500, 250)
    results["go_100k_blocks"] = {
        "files": 5000,
        "blocks": 100000,
        "size_mb": round(go_base.stat().st_size / (1024 * 1024), 2),
        "parse_both_s": round(t_parse, 3),
        "compare_s": round(t_cmp, 3),
        "html_s": round(t_html, 3),
        "html_kb": round(len(html_text.encode("utf-8")) / 1024, 1),
        "cli_s": round(t_cli, 3),
        "delta_pp": round(rep["delta_pp"], 4),
    }

    # Large Python JSON report: 2,000 files x 50 executable lines = 100,000 lines
    py_base = tmp_dir / "large_py_base.json"
    py_head = tmp_dir / "large_py_head.json"
    files_b = {}
    files_h = {}
    exec_all = list(range(1, 36))
    miss_all = list(range(36, 51))
    exec_gain = list(range(1, 37))
    miss_gain = list(range(37, 51))
    for i in range(2000):
        name = f"src/big/pkg{i // 20:03d}/mod_{i:04d}.py"
        files_b[name] = {"executed_lines": exec_all, "missing_lines": miss_all, "excluded_lines": [51, 52]}
        if i % 10 == 0:
            files_h[name] = {"executed_lines": exec_gain, "missing_lines": miss_gain, "excluded_lines": [51, 52]}
        else:
            files_h[name] = files_b[name]
    py_base.write_text(json.dumps({"meta": {"format": 3, "version": "7.18.0", "branch_coverage": False}, "files": files_b}), encoding="utf-8")
    py_head.write_text(json.dumps({"meta": {"format": 3, "version": "7.18.0", "branch_coverage": False}, "files": files_h}), encoding="utf-8")

    t0 = time.perf_counter()
    pp_b = coverwhy.read_profile(py_base)
    pp_h = coverwhy.read_profile(py_head)
    t_parse = time.perf_counter() - t0
    t1 = time.perf_counter()
    prep = coverwhy.compare(pp_b, pp_h, by_package=True)
    t_cmp = time.perf_counter() - t1
    t2 = time.perf_counter()
    phtml = coverwhy.render_html(prep)
    t_html = time.perf_counter() - t2
    t3 = time.perf_counter()
    cli = run([*cv, str(py_base), str(py_head), "--by-package", "--json"])
    t_cli = time.perf_counter() - t3
    check_benchmark_output(cli.stdout, prep, [70000, 100000], [70200, 100000], 200, 100)
    results["py_100k_lines"] = {
        "files": 2000,
        "lines": 100000,
        "size_mb": round(py_base.stat().st_size / (1024 * 1024), 2),
        "parse_both_s": round(t_parse, 3),
        "compare_s": round(t_cmp, 3),
        "html_s": round(t_html, 3),
        "html_kb": round(len(phtml.encode("utf-8")) / 1024, 1),
        "cli_s": round(t_cli, 3),
        "delta_pp": round(prep["delta_pp"], 4),
    }

    peak = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss
    results["peak_rss_mb_in_process"] = round(peak / (1024 ** (2 if sys.platform == "darwin" else 1)), 1)
    return results


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--work-root", type=Path,
                        help="parent for a new private run directory (default: system temp)")
    parser.add_argument("--output", type=Path, help="write results to a new file instead of the run directory")
    args = parser.parse_args()
    if not __debug__:
        parser.error("validation checks require assertions; do not use Python -O or PYTHONOPTIMIZE")
    if args.output is not None and args.output.exists():
        parser.error("--output must name a new file")

    for tool in ("git", "go"):
        if shutil.which(tool) is None:
            raise SystemExit(f"Required tool not found on PATH: {tool}")

    run_root = new_run_directory(args.work_root)
    print(f"Validation files: {run_root}", flush=True)
    repos_dir, work_dir, prof_dir = (run_root / name for name in ("repos", "work", "profiles"))
    for directory in (repos_dir, work_dir, prof_dir):
        directory.mkdir()
    output_path = args.output or (run_root / "results.json")
    coverwhy_repo, cw_sha = ensure_repo(repos_dir, "coverwhy", COVERWHY_URL, COVERWHY_SHA)
    cw_venv = run_root / "coverwhy-venv"
    run([sys.executable, "-m", "venv", str(cw_venv)])
    run([str(cw_venv / "bin" / "pip"), "install", "--quiet", str(coverwhy_repo)])
    cv = coverwhy_command(cw_venv)
    report = {"provenance": {"coverwhy_sha": cw_sha, "python": sys.version.split()[0],
                             "go": run(["go", "version"]).stdout.strip()},
              "go_baselines": {}, "python_baselines": {}, "scenarios": {}, "action_checks": {},
              "failure_matrix": {}, "benchmarks": {}}

    # 1. Go baselines
    for name, url, lic, pinned_sha in GO_REPOS:
        repo_path, sha = ensure_repo(repos_dir, name, url, pinned_sha=pinned_sha)
        assert sha == pinned_sha, f"{name}: expected {pinned_sha}, got {sha}"
        wdir = work_dir / name
        copy_worktree(repo_path, wdir)
        prof = prof_dir / f"{name}.out"
        (cov, tot, blocks), nat_pct = run_go_tests(wdir, prof)
        cw = json.loads(run([*cv, str(prof), "--json"]).stdout)
        assert cw["total"] == [cov, tot], f"{name}: {cw['total']} != {[cov, tot]}"
        assert abs(sum(r["covered"] for r in cw["packages"]) - cov) == 0
        exact_pct = float(Fraction(cov, tot) * 100)
        assert abs(cw["pct"] - exact_pct) < 1e-12
        report["go_baselines"][name] = {
            "url": url, "license": lic, "sha": sha,
            "covered": cov, "total": tot, "blocks": blocks,
            "native_go_tool_cover": nat_pct,
            "coverwhy_pct": round(cw["pct"], 2),
            "files": len(cw["files"]), "packages": len(cw["packages"]),
            "exact_match": True,
        }
        print(f"[Go baseline] {name} @ {sha[:10]}: {cov}/{tot} ({cw['pct']:.2f}%) == native {nat_pct}")

    # 2. Go real-world scenarios on pflag (add test, delete untested code, exclude, rename)
    pflag_src = repos_dir / "pflag"
    pflag_base = prof_dir / "pflag.out"

    # Scenario: Go delete untested code (remove bool_slice.go + its test? Wait: better delete a standalone file like golangflag.go OR unreferenced bytes.go helper!)
    # Actually copy pflag and delete count.go + count_test.go? Better check if count.go is self-contained, OR drop an isolated file in testify!
    w_pflag_add = work_dir / "pflag_add_test"
    copy_worktree(pflag_src, w_pflag_add)
    add_test = w_pflag_add / "coverwhy_val_test.go"
    add_test.write_text(
        'package pflag\n'
        'import "testing"\n'
        'func TestCoverWhyBytesExtra(t *testing.T) {\n'
        '\tvar b []byte\n'
        '\tfs := NewFlagSet("cw", ContinueOnError)\n'
        '\tfs.BytesHexVarP(&b, "hex", "x", []byte{0x0a}, "hex")\n'
        '\tif err := fs.Parse([]string{"--hex", "0A0B"}); err != nil { t.Fatal(err) }\n'
        '\t_ = fs.Lookup("hex").Value.Type()\n'
        '\tif _, err := fs.GetBytesHex("hex"); err != nil { t.Fatal(err) }\n'
        '\tif _, err := fs.GetBytesHex("missing"); err == nil { t.Fatal("expected err") }\n'
        '\tvar b2 []byte\n'
        '\tfs.BytesBase64VarP(&b2, "b64", "b", []byte("hi"), "b64")\n'
        '\t_ = fs.Lookup("b64").Value.Type()\n'
        '\tif err := fs.Parse([]string{"--b64", "aGVsbG8="}); err != nil { t.Fatal(err) }\n'
        '\tif _, err := fs.GetBytesBase64("b64"); err != nil { t.Fatal(err) }\n'
        '\tif _, err := fs.GetBytesBase64("missing"); err == nil { t.Fatal("expected err") }\n'
        '\tif err := fs.Lookup("hex").Value.Set("ZZ"); err == nil { t.Fatal("expected err") }\n'
        '\tif err := fs.Lookup("b64").Value.Set("%%%"); err == nil { t.Fatal("expected err") }\n'
        '}\n',
        encoding="utf-8",
    )
    prof_add = prof_dir / "pflag_add.out"
    (ac, at, _), anat = run_go_tests(w_pflag_add, prof_add)
    cmp_add = json.loads(run([*cv, str(pflag_base), str(prof_add), "--by-package", "--json"]).stdout)
    txt_add = run([*cv, str(pflag_base), str(prof_add)]).stdout
    assert cmp_add["after"] == [ac, at]
    assert abs(sum(f["impact_pp"] for f in cmp_add["files"]) - cmp_add["delta_pp"]) < 1e-10
    report["scenarios"]["go_add_test_pflag"] = {
        "before": cmp_add["before"], "after": cmp_add["after"], "delta_pp": round(cmp_add["delta_pp"], 4),
        "native_after": anat, "scope_changed": cmp_add["scope_changed"],
        "verdict": txt_add.splitlines()[1] if len(txt_add.splitlines()) > 1 else "",
    }
    print(f"[Go add test] pflag: {cmp_add['before']} -> {cmp_add['after']} ({cmp_add['delta_pp']:+.3f} pp)")

    # Scenario: Go delete untested code (remove real testify/http package or append untested file in base and delete it? Better: compare real pflag vs pflag with --exclude of lowest file, AND real delete of standalone file in pflag!)
    # Let's check deleting github.com/spf13/pflag/bytes.go? No, tests reference it; instead create a real multi-pkg Go copy of testify where base includes a standalone untested package/file (`http/` or `require/`): check deleting testify's untested subpackage `http`!
    w_testify_del = work_dir / "testify_del"
    copy_worktree(repos_dir / "testify", w_testify_del)
    del_target = "http"  # The pinned testify tree includes this standalone package.
    shutil.rmtree(w_testify_del / del_target)
    prof_testify_del = prof_dir / "testify_del.out"
    (tc, tt, _), tnat = run_go_tests(w_testify_del, prof_testify_del)
    cmp_tdel = json.loads(run([*cv, str(prof_dir / "testify.out"), str(prof_testify_del), "--by-package", "--json"]).stdout)
    txt_tdel = run([*cv, str(prof_dir / "testify.out"), str(prof_testify_del)]).stdout
    assert cmp_tdel["after"] == [tc, tt]
    assert cmp_tdel["scope_changed"] is True
    report["scenarios"]["go_delete_subpkg_testify"] = {
        "removed_package": del_target,
        "before": cmp_tdel["before"], "after": cmp_tdel["after"],
        "delta_pp": round(cmp_tdel["delta_pp"], 4), "native_after": tnat,
        "scope_changed": cmp_tdel["scope_changed"],
        "verdict": txt_tdel.splitlines()[1] if len(txt_tdel.splitlines()) > 1 else "",
    }
    print(f"[Go delete pkg] testify (-{del_target}): {cmp_tdel['before']} -> {cmp_tdel['after']} ({cmp_tdel['delta_pp']:+.3f} pp)")

    # Scenario: Go --exclude real low-coverage file in pflag
    cmp_excl = json.loads(run([*cv, str(pflag_base), str(pflag_base), "--exclude", "*bytes.go", "--json"]).stdout)
    single_no_bytes = json.loads(run([*cv, str(pflag_base), "--exclude", "*bytes.go", "--json"]).stdout)
    report["scenarios"]["go_exclude_pflag_bytes"] = {
        "full_total": report["go_baselines"]["pflag"]["covered"],
        "full_stmts": report["go_baselines"]["pflag"]["total"],
        "excluded_total": single_no_bytes["total"],
        "excluded_pct": round(single_no_bytes["pct"], 2),
        "identity_delta": cmp_excl["delta_pp"],
    }
    print(f"[Go exclude] pflag without *bytes.go: {single_no_bytes['total']} ({single_no_bytes['pct']:.2f}%)")

    # Scenario: Go file rename (rename bytes.go -> bytes_renamed.go in pflag disposable copy)
    w_pflag_ren = work_dir / "pflag_rename"
    copy_worktree(pflag_src, w_pflag_ren)
    (w_pflag_ren / "bytes.go").rename(w_pflag_ren / "bytes_renamed.go")
    prof_ren = prof_dir / "pflag_rename.out"
    (rc, rt, _), _ = run_go_tests(w_pflag_ren, prof_ren)
    ren_run = run([*cv, str(pflag_base), str(prof_ren), "--strict-scope", "--json"], check=False)
    assert ren_run.returncode == 1
    cmp_ren = json.loads(ren_run.stdout)
    assert cmp_ren["after"] == [rc, rt]
    assert cmp_ren["delta_pp"] == 0.0
    assert cmp_ren["scope_changed"] is True
    assert {f["scope"] for f in cmp_ren["files"]} == {"base-only", "head-only"}
    report["scenarios"]["go_rename_pflag"] = {
        "before": cmp_ren["before"], "after": cmp_ren["after"],
        "delta_pp": cmp_ren["delta_pp"], "strict_scope_exit": ren_run.returncode,
        "changed_files": [(f["file"], f["scope"]) for f in cmp_ren["files"]],
    }
    print(f"[Go rename] pflag bytes.go -> bytes_renamed.go: delta={cmp_ren['delta_pp']}, strict exit={ren_run.returncode}")

    # Scenario: Go multi-module directory add/remove + threshold gate on added module
    go_mdir_b = prof_dir / "go_mdir_base"
    go_mdir_h = prof_dir / "go_mdir_head"
    for d in (go_mdir_b, go_mdir_h):
        d.mkdir()
    shutil.copy(prof_dir / "pflag.out", go_mdir_b / "pflag.out")
    shutil.copy(prof_dir / "gjson.out", go_mdir_b / "gjson.out")
    shutil.copy(prof_dir / "pflag.out", go_mdir_h / "pflag.out")
    shutil.copy(prof_dir / "testify.out", go_mdir_h / "testify.out")
    mdir_run = run([*cv, str(go_mdir_b), str(go_mdir_h), "--min-coverage", "95", "--json"], check=False)
    assert mdir_run.returncode == 1
    mdir_data = json.loads(mdir_run.stdout)
    assert mdir_data["missing_in_head"] == ["gjson.out"]
    assert mdir_data["missing_in_base"] == ["testify.out"]
    assert "testify.out" in mdir_run.stderr
    assert mdir_data["head_only_totals"]["testify.out"] == [
        report["go_baselines"]["testify"]["covered"],
        report["go_baselines"]["testify"]["total"],
    ]
    report["scenarios"]["go_multimodule_dir"] = {
        "missing_in_head": mdir_data["missing_in_head"],
        "missing_in_base": mdir_data["missing_in_base"],
        "head_only_totals": mdir_data["head_only_totals"],
        "min_coverage_95_exit": mdir_run.returncode,
        "stderr": mdir_run.stderr.strip().splitlines(),
    }
    print(f"[Go multimodule] missing_in_head={mdir_data['missing_in_head']}, missing_in_base={mdir_data['missing_in_base']}, gate exit={mdir_run.returncode}")

    # 3. Python baselines (line + branch)
    py_venvs = {}
    for name, url, lic, pinned_sha, src, extra in PY_REPOS:
        repo_path, sha = ensure_repo(repos_dir, name, url, pinned_sha=pinned_sha)
        assert sha == pinned_sha, f"{name}: expected {pinned_sha}, got {sha}"
        wdir = work_dir / name
        copy_worktree(repo_path, wdir)
        rcfile = prof_dir / f"{name}.coveragerc"
        rcfile.write_text(f"[run]\nrelative_files = true\nsource = {src}\n", encoding="utf-8")
        venv_py = prepare_py_venv(run_root / f"venv-{name}", wdir, extra)
        py_venvs[name] = (venv_py, rcfile)
        line_json = prof_dir / f"{name}.json"
        br_json = prof_dir / f"{name}-branch.json"
        cov, tot, excl, nat = run_py_tests(wdir, venv_py, rcfile, line_json, branch=False)
        bcov, btot, bexcl, bnat = run_py_tests(wdir, venv_py, rcfile, br_json, branch=True)
        cw = json.loads(run([*cv, str(line_json), "--json"]).stdout)
        bcw = json.loads(run([*cv, str(br_json), "--json"]).stdout)
        assert cw["total"] == [cov, tot] == [nat["covered_lines"], nat["num_statements"]]
        assert cw["excluded_total"] == excl == nat["excluded_lines"]
        assert bcw["total"] == [bcov, btot] == [bnat["covered_lines"], bnat["num_statements"]]
        assert bcw["branch_data_ignored"] is True
        report["python_baselines"][name] = {
            "url": url, "license": lic, "sha": sha,
            "covered": cov, "total": tot, "excluded": excl,
            "native_line_pct": round(nat["percent_statements_covered"], 2),
            "coverwhy_line_pct": round(cw["pct"], 2),
            "branch_native_combined_pct": round(bnat["percent_covered"], 2),
            "branch_native_line_only_pct": round(bnat["percent_statements_covered"], 2),
            "num_branches": bnat.get("num_branches", 0),
            "covered_branches": bnat.get("covered_branches", 0),
            "coverwhy_on_branch_pct": round(bcw["pct"], 2),
            "branch_data_ignored": bcw["branch_data_ignored"],
            "files": len(cw["files"]),
            "exact_match": True,
            "dependencies": {item["name"]: item["version"] for item in json.loads(
                run([str(venv_py), "-m", "pip", "list", "--format=json"]).stdout)},
        }
        print(f"[Py baseline] {name} @ {sha[:10]}: lines {cov}/{tot} ({cw['pct']:.2f}%) excl={excl} | branch combined={bnat['percent_covered']:.2f}% vs line={bcw['pct']:.2f}%")

    # 4. Python real-world scenarios
    # Scenario: Python add test (pluggy full suite is 889/889 = 100.00%, so compare running
    # a single test module vs adding the rest of pluggy's real test suite!)
    w_pluggy_add = work_dir / "pluggy"
    pluggy_py, pluggy_rc = py_venvs["pluggy"]
    prof_pluggy_partial = prof_dir / "pluggy_partial.json"
    env_p = {**os.environ, "PYTHONPATH": str(w_pluggy_add / "src")}
    run([str(pluggy_py), "-m", "coverage", "erase", f"--rcfile={pluggy_rc}"], cwd=w_pluggy_add, env=env_p)
    run([str(pluggy_py), "-m", "coverage", "run", f"--rcfile={pluggy_rc}", "-m", "pytest", "-q", "testing/test_hookcaller.py"], cwd=w_pluggy_add, env=env_p)
    run([str(pluggy_py), "-m", "coverage", "json", f"--rcfile={pluggy_rc}", "-o", str(prof_pluggy_partial)], cwd=w_pluggy_add, env=env_p)
    pc, pt, _, pnat = independent_py_totals(prof_dir / "pluggy.json")
    cmp_padd = json.loads(run([*cv, str(prof_pluggy_partial), str(prof_dir / "pluggy.json"), "--by-package", "--json"]).stdout)
    txt_padd = run([*cv, str(prof_pluggy_partial), str(prof_dir / "pluggy.json")]).stdout
    assert cmp_padd["after"] == [pc, pt]
    assert cmp_padd["delta_pp"] > 0 and cmp_padd["after"][0] > cmp_padd["before"][0]
    report["scenarios"]["py_add_test_pluggy"] = {
        "base_command": "pytest testing/test_hookcaller.py",
        "head_command": "pytest (full suite)",
        "before": cmp_padd["before"], "after": cmp_padd["after"],
        "delta_pp": round(cmp_padd["delta_pp"], 4), "native_after_pct": round(pnat["percent_statements_covered"], 2),
        "verdict": txt_padd.splitlines()[1] if len(txt_padd.splitlines()) > 1 else "",
    }
    print(f"[Py add test] pluggy: {cmp_padd['before']} -> {cmp_padd['after']} ({cmp_padd['delta_pp']:+.3f} pp)")

    # Scenario: Python delete untested OS-specific module (platformdirs: remove windows.py or omit it!)
    # Removing windows.py breaks imports in platformdirs/__init__.py, so omit it via --exclude on real profile OR remove unused ios.py if unimported; let's check both!
    pdir_single = json.loads(run([*cv, str(prof_dir / "platformdirs.json"), "--json"]).stdout)
    win_row = next((f for f in pdir_single["files"] if f["file"].endswith("windows.py")), None)
    pdir_no_win = json.loads(run([*cv, str(prof_dir / "platformdirs.json"), "--exclude", "*windows.py", "--json"]).stdout)
    # Also simulate real deleted file in a copy by comparing real platformdirs vs copy omitting *windows.py/*macos.py/*android.py in coverage.py itself!
    plat_py, plat_rc = py_venvs["platformdirs"]
    plat_omit_rc = prof_dir / "platformdirs_omit.coveragerc"
    plat_omit_rc.write_text(
        "[run]\nrelative_files = true\nsource = src/platformdirs\nomit = \n    */windows.py\n    */macos.py\n",
        encoding="utf-8",
    )
    prof_plat_omit = prof_dir / "platformdirs_omit.json"
    run_py_tests(work_dir / "platformdirs", plat_py, plat_omit_rc, prof_plat_omit, branch=False)
    cmp_pdel = json.loads(run([*cv, str(prof_dir / "platformdirs.json"), str(prof_plat_omit), "--by-package", "--json"]).stdout)
    txt_pdel = run([*cv, str(prof_dir / "platformdirs.json"), str(prof_plat_omit)]).stdout
    report["scenarios"]["py_omit_platform_modules_platformdirs"] = {
        "windows_py_before": win_row,
        "exclude_cli_total": pdir_no_win["total"],
        "exclude_cli_pct": round(pdir_no_win["pct"], 2),
        "before": cmp_pdel["before"], "after": cmp_pdel["after"],
        "delta_pp": round(cmp_pdel["delta_pp"], 4),
        "scope_changed": cmp_pdel["scope_changed"],
        "verdict": txt_pdel.splitlines()[1] if len(txt_pdel.splitlines()) > 1 else "",
    }
    print(f"[Py omit windows+macos] platformdirs: {cmp_pdel['before']} -> {cmp_pdel['after']} ({cmp_pdel['delta_pp']:+.3f} pp)")

    # Scenario: Python # pragma: no cover on markupsafe (mark an uncovered line in _native.py or __init__.py)
    w_ms_pragma = work_dir / "markupsafe_pragma"
    copy_worktree(repos_dir / "markupsafe", w_ms_pragma)
    ms_py, ms_rc = py_venvs["markupsafe"]
    ms_init = w_ms_pragma / "src" / "markupsafe" / "__init__.py"
    ms_data = json.loads((prof_dir / "markupsafe.json").read_text(encoding="utf-8"))
    init_entry = ms_data["files"]["src/markupsafe/__init__.py"]
    pragma_applied = False
    if init_entry["missing_lines"]:
        target_ln = init_entry["missing_lines"][0]
        src_lines = ms_init.read_text(encoding="utf-8").splitlines()
        src_lines[target_ln - 1] = src_lines[target_ln - 1] + "  # pragma: no cover"
        ms_init.write_text("\n".join(src_lines) + "\n", encoding="utf-8")
        pragma_applied = True
    else:
        # fallback: append an uncovered function with pragma: no cover
        ms_init.write_text(ms_init.read_text(encoding="utf-8") + "\ndef _cw_excluded():  # pragma: no cover\n    return 1\n", encoding="utf-8")
    prof_ms_pragma = prof_dir / "markupsafe_pragma.json"
    env_ms = {**os.environ, "PYTHONPATH": str(w_ms_pragma / "src")}
    run([str(ms_py), "-m", "coverage", "erase", f"--rcfile={ms_rc}"], cwd=w_ms_pragma, env=env_ms)
    run([str(ms_py), "-m", "coverage", "run", f"--rcfile={ms_rc}", "-m", "pytest", "-q"], cwd=w_ms_pragma, env=env_ms)
    run([str(ms_py), "-m", "coverage", "json", f"--rcfile={ms_rc}", "-o", str(prof_ms_pragma)], cwd=w_ms_pragma, env=env_ms)
    cmp_ms = json.loads(run([*cv, str(prof_dir / "markupsafe.json"), str(prof_ms_pragma), "--json"]).stdout)
    report["scenarios"]["py_pragma_markupsafe"] = {
        "hid_existing_missing_line": pragma_applied,
        "before": cmp_ms["before"], "after": cmp_ms["after"],
        "excluded_before": cmp_ms["excluded_before"], "excluded_after": cmp_ms["excluded_after"],
        "delta_pp": round(cmp_ms["delta_pp"], 4),
    }
    print(f"[Py pragma] markupsafe: excl {cmp_ms['excluded_before']} -> {cmp_ms['excluded_after']}, delta={cmp_ms['delta_pp']:+.3f} pp")

    # Scenario: Python rename (pluggy _warnings.py -> _warnings_renamed.py in disposable copy)
    w_pluggy_ren = work_dir / "pluggy_rename"
    copy_worktree(repos_dir / "pluggy", w_pluggy_ren)
    (w_pluggy_ren / "src" / "pluggy" / "_warnings.py").rename(w_pluggy_ren / "src" / "pluggy" / "_warnings_renamed.py")
    for f in list((w_pluggy_ren / "src").rglob("*.py")) + list((w_pluggy_ren / "testing").rglob("*.py")):
        t = f.read_text(encoding="utf-8")
        new_t = re.sub(r"\b_warnings\b", "_warnings_renamed", t)
        if new_t != t:
            f.write_text(new_t, encoding="utf-8")
    prof_pren = prof_dir / "pluggy_rename.json"
    env_pr = {**os.environ, "PYTHONPATH": str(w_pluggy_ren / "src")}
    run([str(pluggy_py), "-m", "coverage", "erase", f"--rcfile={pluggy_rc}"], cwd=w_pluggy_ren, env=env_pr)
    run([str(pluggy_py), "-m", "coverage", "run", f"--rcfile={pluggy_rc}", "-m", "pytest", "-q"], cwd=w_pluggy_ren, env=env_pr)
    run([str(pluggy_py), "-m", "coverage", "json", f"--rcfile={pluggy_rc}", "-o", str(prof_pren)], cwd=w_pluggy_ren, env=env_pr)
    pren_run = run([*cv, str(prof_dir / "pluggy.json"), str(prof_pren), "--strict-scope", "--json"], check=False)
    expected = independent_py_totals(prof_dir / "pluggy.json")[:2]
    cmp_pren = validate_rename(pren_run, expected, "src/pluggy/_warnings.py", "src/pluggy/_warnings_renamed.py")
    report["scenarios"]["py_rename_pluggy"] = {
        "before": cmp_pren["before"], "after": cmp_pren["after"],
        "delta_pp": cmp_pren["delta_pp"], "strict_scope_exit": pren_run.returncode,
        "scope_changed": cmp_pren["scope_changed"],
    }
    print(f"[Py rename] pluggy _warnings.py -> _warnings_renamed.py: delta={cmp_pren['delta_pp']}, strict exit={pren_run.returncode}")

    # 5. Cross-platform Windows paths on real pflag.out & pluggy.json
    pflag_win = prof_dir / "pflag_win.out"
    pflag_win.write_text(
        Path(pflag_base).read_text(encoding="utf-8").replace("github.com/spf13/pflag/", "C:\\repo\\pflag\\"),
        encoding="utf-8",
    )
    pflag_win_b = prof_dir / "pflag_win_slash.out"
    pflag_win_b.write_text(
        Path(pflag_base).read_text(encoding="utf-8").replace("github.com/spf13/pflag/", "C:/repo/pflag/"),
        encoding="utf-8",
    )
    win_exact = run([*cv, str(pflag_win_b), str(pflag_win), "--strict-scope", "--json"], check=False)
    win_norm = run([*cv, str(pflag_win_b), str(pflag_win), "--strict-scope", "--normalize-separators", "--json"], check=False)
    assert win_exact.returncode == 1 and win_norm.returncode == 0
    report["scenarios"]["cross_platform_windows_pflag"] = {
        "without_normalize_exit": win_exact.returncode,
        "with_normalize_exit": win_norm.returncode,
        "normalized_scope_changed": json.loads(win_norm.stdout)["scope_changed"],
    }

    # Exact Fraction boundary on real pflag.out (1749/2282)
    cov_pf, tot_pf = report["go_baselines"]["pflag"]["covered"], report["go_baselines"]["pflag"]["total"]
    exact_frac = f"{cov_pf * 100}/{tot_pf}"
    above_frac = f"{cov_pf * 100 + 1}/{tot_pf}"
    t_pass = run([*cv, str(pflag_base), "--min-coverage", exact_frac], check=False)
    t_fail = run([*cv, str(pflag_base), "--min-coverage", above_frac], check=False)
    assert t_pass.returncode == 0 and t_fail.returncode == 1
    report["scenarios"]["exact_threshold_real_pflag"] = {
        "ratio": f"{cov_pf}/{tot_pf}",
        "exact_pass_exit": t_pass.returncode,
        "plus_1_numerator_fail_exit": t_fail.returncode,
    }

    # 6. Action summary.py simulation on real Go & Python reports
    summary_py = coverwhy_repo / "summary.py"
    act_out = prof_dir / "gh_output"
    act_sum = prof_dir / "gh_summary.md"
    for label, env_extra, exp_rc in [
        ("go_pflag_compare", {"COVER_BASE": str(pflag_base), "COVER_HEAD": str(prof_add), "COVER_FORMAT": "go", "COVER_BY_PACKAGE": "true", "COVER_MIN_COVERAGE": "75"}, 0),
        ("py_pluggy_branch_single", {"COVER_BASE": "", "COVER_HEAD": str(prof_dir / "pluggy-branch.json"), "COVER_FORMAT": "coverage-py", "COVER_BY_PACKAGE": "true", "COVER_MIN_COVERAGE": "100"}, 0),
        ("py_platformdirs_omit", {"COVER_BASE": str(prof_dir / "platformdirs.json"), "COVER_HEAD": str(prof_plat_omit), "COVER_FORMAT": "coverage-py", "COVER_BY_PACKAGE": "true", "COVER_STRICT": "true"}, 1),
    ]:
        act_out.write_text("", encoding="utf-8")
        act_sum.write_text("", encoding="utf-8")
        env = {
            **os.environ,
            "COVER_STRICT": "false", "COVER_NORMALIZE": "false", "COVER_BY_PACKAGE": "false",
            "COVER_EXCLUDE": "", "COVER_MIN_COVERAGE": "", "COVER_MAX_DROP_PP": "",
            "GITHUB_OUTPUT": str(act_out), "GITHUB_STEP_SUMMARY": str(act_sum),
            **env_extra,
        }
        r = run([sys.executable, "-I", str(summary_py)], env=env, check=False)
        assert r.returncode == exp_rc, f"{label}: got {r.returncode}, expected {exp_rc}: {r.stderr}"
        counter = independent_go_totals if env["COVER_FORMAT"] == "go" else independent_py_totals
        before = counter(env["COVER_BASE"])[:2] if env["COVER_BASE"] else None
        after = counter(env["COVER_HEAD"])[:2]
        unit = "statements" if env["COVER_FORMAT"] == "go" else "executable lines"
        outputs = validate_action_outputs(act_out, act_sum, before, after, label == "py_platformdirs_omit", unit)
        report["action_checks"][label] = {
            "exit_code": r.returncode,
            "outputs": outputs,
            "summary_bytes": len(act_sum.read_bytes()),
        }

    # 7. Failure handling matrix
    bad_xml = prof_dir / "bad.xml"
    bad_xml.write_text("<coverage/>", encoding="utf-8")
    bad_lcov = prof_dir / "bad.info"
    bad_lcov.write_text("TN:\nSF:a.js\nend_of_record\n", encoding="utf-8")
    bad_nan = prof_dir / "bad_nan.json"
    bad_nan.write_text('{"meta":{"format":3},"files":{"a.py":{"executed_lines":[1],"missing_lines":[],"summary":{"percent_covered":NaN}}}}', encoding="utf-8")
    bad_dup = prof_dir / "bad_dup.json"
    bad_dup.write_text('{"meta":{"format":3},"files":{"a.py":{"executed_lines":[1],"missing_lines":[]},"a.py":{"executed_lines":[],"missing_lines":[1]}}}', encoding="utf-8")
    for label, cmd, exp_rc in [
        ("mixed_go_py", [*cv, str(pflag_base), str(prof_dir / "pluggy.json")], 2),
        ("xml_input", [*cv, str(bad_xml)], 2),
        ("lcov_input", [*cv, str(bad_lcov)], 2),
        ("nan_json", [*cv, str(bad_nan)], 2),
        ("dup_json_key", [*cv, str(bad_dup)], 2),
        ("all_excluded", [*cv, str(pflag_base), "--exclude", "*"], 2),
        ("missing_file", [*cv, str(prof_dir / "nope.out")], 2),
        ("bad_threshold", [*cv, str(pflag_base), "--min-coverage", "105"], 2),
    ]:
        r = run(cmd, check=False)
        assert r.returncode == exp_rc, f"{label}: got {r.returncode}, expected {exp_rc}"
        report["failure_matrix"][label] = {"exit_code": r.returncode, "stderr_line": r.stderr.strip().splitlines()[-1]}

    # 8. Large-report performance benchmarks
    report["benchmarks"] = validate_benchmarks(cv, coverwhy_repo, prof_dir)
    print("[Benchmarks]", json.dumps(report["benchmarks"], indent=2))

    with output_path.open("x", encoding="utf-8") as out:
        json.dump(report, out, indent=2)
        out.write("\n")
    print(f"Saved complete validation results to {output_path}")


if __name__ == "__main__":
    main()
