"""Alternating-run wall time and peak RSS for coverwhy-check on a generated LCOV.

    python bench.py --base DIR_OF_76edc89 --candidate DIR --work EMPTY_DIR

Variants: baseline line-only, candidate line-only, candidate with branch and
function gates. Every run's verdict and counts are checked against the
generator's own tallies. POSIX only (os.wait4).
"""
import argparse
import json
import os
import platform
import statistics
import subprocess
import sys
import time

FILES, LINES, BRANCH_LINES, FUNCTIONS = 2000, 250, 25, 10


def generate(work):
    os.makedirs(f"{work}/src", exist_ok=True)
    text = "".join(f"x{i} = {i}\n" for i in range(1, LINES + 1))
    out, diff = [], []
    total = {"lines": [0, 0], "branches": [0, 0], "functions": [0, 0]}
    patch = {"lines": [0, 0], "branches": [0, 0], "functions": [0, 0]}
    for f in range(FILES):
        path = f"src/f{f:04d}.py"
        with open(f"{work}/{path}", "w") as handle:
            handle.write(text)
        changed = f % 100 == 0
        rec = [f"SF:{path}"]
        for n in range(FUNCTIONS):
            start = n * 25 + 1
            rec.append(f"FN:{start},fn_{f}_{n}")
        for n in range(FUNCTIONS):
            hit = (n + f) % 4 != 0
            rec.append(f"FNDA:{int(hit)},fn_{f}_{n}")
            total["functions"][0] += hit
            total["functions"][1] += 1
            if changed:
                patch["functions"][0] += hit
                patch["functions"][1] += 1
        rec += [f"FNF:{FUNCTIONS}", f"FNH:{sum((n + f) % 4 != 0 for n in range(FUNCTIONS))}"]
        hits = {i: (i + f) % 7 != 0 for i in range(1, LINES + 1)}
        brh = 0
        for b in range(BRANCH_LINES):
            line = b * 10 + 2
            for k in range(2):
                taken = int(hits[line] and (k == 0 or (b + f) % 3 == 0))
                brh += taken
                rec.append(f"BRDA:{line},0,{k},{taken}")
                total["branches"][1] += 1
                total["branches"][0] += taken
                if changed:
                    patch["branches"][0] += taken
                    patch["branches"][1] += 1
        rec += [f"BRF:{BRANCH_LINES * 2}", f"BRH:{brh}"]
        rec += [f"DA:{i},{int(h)}" for i, h in hits.items()]
        rec += [f"LF:{LINES}", f"LH:{sum(hits.values())}", "end_of_record"]
        out.append("\n".join(rec) + "\n")
        total["lines"][0] += sum(hits.values())
        total["lines"][1] += LINES
        if changed:  # the whole file is new in the diff
            patch["lines"][0] += sum(hits.values())
            patch["lines"][1] += LINES
            diff.append(f"diff --git a/{path} b/{path}\nnew file mode 100644\n--- /dev/null\n+++ b/{path}\n"
                        f"@@ -0,0 +1,{LINES} @@\n" + "".join("+" + t + "\n" for t in text.splitlines()))
    with open(f"{work}/cov.info", "w") as handle:
        handle.write("".join(out))
    with open(f"{work}/change.diff", "w") as handle:
        handle.write("".join(diff))
    base = {"schema_version": 1, "flags": {"u": {"format": "lcov", "reports": ["cov.info"]}},
            "project": {"min": "50"}, "patch": {"min": "50"}}
    with open(f"{work}/line.json", "w") as handle:
        json.dump(base, handle)
    gate = {"project": {"min": "50"}, "patch": {"min": "50"}}
    with open(f"{work}/metric.json", "w") as handle:
        json.dump({**base, "branches": gate, "functions": gate}, handle)
    return total, patch


def run(root, work, config):
    code = "import sys; sys.path.insert(0, sys.argv.pop(1)); import coverwhy_policy as p; sys.exit(p.main(sys.argv[1:]))"
    with open(f"{work}/out.json", "wb") as out:
        started = time.perf_counter()
        process = subprocess.Popen([sys.executable, "-c", code, root, "--config", config, "--diff", "change.diff",
                                    "--json"], cwd=work, stdout=out)
        _, status, usage = os.wait4(process.pid, 0)
        wall = time.perf_counter() - started
        process.returncode = os.waitstatus_to_exitcode(status)
    with open(f"{work}/out.json", "rb") as handle:
        report = json.load(handle)
    rss = usage.ru_maxrss / (1024 if sys.platform != "darwin" else 1024 * 1024)
    return wall, rss, process.returncode, report


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--base", required=True)
    parser.add_argument("--candidate", required=True)
    parser.add_argument("--work", required=True)
    parser.add_argument("--runs", type=int, default=7)
    args = parser.parse_args()
    total, patch = generate(args.work)
    variants = [("base line-only", os.path.abspath(args.base), "line.json"),
                ("candidate line-only", os.path.abspath(args.candidate), "line.json"),
                ("candidate metric gates", os.path.abspath(args.candidate), "metric.json")]
    samples = {name: [] for name, _, _ in variants}
    loads = [os.getloadavg()]
    line_scopes = None
    for i in range(args.runs):
        for name, root, config in variants[i % 3:] + variants[:i % 3]:
            wall, rss, code, report = run(root, args.work, config)
            row = report["scopes"]["total"]
            assert code == 0 and report["verdict"] == "pass", (name, code, report["problems"][:3])
            assert [row["covered"], row["measured"]] == total["lines"], name
            assert [row["patch"]["covered"], row["patch"]["measured"]] == patch["lines"], name
            if config == "line.json":
                line_scopes = line_scopes or report["scopes"]
                assert report["scopes"] == line_scopes, name
            else:
                for metric in ("branches", "functions"):
                    got = row["metrics"][metric]
                    assert [got["project"]["covered"], got["project"]["measured"]] == total[metric], metric
                    assert [got["patch"]["covered"], got["patch"]["measured"]] == patch[metric], metric
            samples[name].append((wall, rss))
        loads.append(os.getloadavg())
    print(f"{platform.platform()} Python {platform.python_version()} {os.cpu_count()} CPUs")
    print(f"workload: {FILES} files, {total['lines'][1]} lines, {total['branches'][1]} branch outcomes, "
          f"{total['functions'][1]} functions, report {os.path.getsize(args.work + '/cov.info')} bytes; "
          f"{args.runs} alternating runs; load average {loads[0]} .. {loads[-1]}, "
          f"max 1-min {max(x[0] for x in loads):.2f}")
    for name, found in samples.items():
        walls, rss = [w for w, _ in found], [r for _, r in found]
        print(f"{name:24} wall median {statistics.median(walls):6.2f}s (min {min(walls):.2f}, max {max(walls):.2f}); "
              f"peak RSS median {statistics.median(rss):6.1f} MiB (min {min(rss):.1f}, max {max(rss):.1f})")


if __name__ == "__main__":
    main()
