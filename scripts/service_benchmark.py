#!/usr/bin/env python3
"""Compare CoverWhy checkouts on identical generated inputs (Linux and macOS).

    python scripts/service_benchmark.py base=../base080 w7=../w7 svc=. --json result.json
    python scripts/service_benchmark.py w7=../w7 svc=. --lines 1000 --service-runs 5    harness check only

Each checkout is a path or NAME=PATH; the first that supports a case is its reference. Every
measurement is a new process, in alternating order (A B, B A, ...). If the checkouts do not print
identical bytes for a case, its timing comparison is INVALID and no ratio is given.
See docs/service-benchmarks.md for the cases and for what the numbers do not show.

Exit 0: all runs completed and all comparisons are valid. 1: a run failed or a comparison is
invalid (results are still printed). 2: unusable arguments.
"""
import argparse
import hashlib
import json
import os
from pathlib import Path
import platform
import pstats
import random
import re
import shutil
import statistics
import subprocess
import sys
import tempfile
import time

LINES_PER_FILE = 500
FLAGS = 4
SHARDS = 8
SCOPES = 40
COMMIT = "a" * 40
POLICY = "coverwhy_policy.py"
SERVICE = "coverwhy_service.py"
# Cases in one group are alternated together, so one and many shards see the same machine conditions.
GROUPS = (("compare-lcov",), ("policy-lines",), ("policy-metrics",), ("policy-flags",),
          ("policy-one-shard", "policy-many-shards"),
          ("service-ingest",), ("service-query-runs",), ("service-query-history",))
CASES = tuple(case for group in GROUPS for case in group)
NEEDS = {case: "coverwhy.py" if case == "compare-lcov" else POLICY if case.startswith("policy") else SERVICE
         for case in CASES}


# ------------------------------------------------------------------ inputs

def source_name(index):
    return "src/pkg%03d/module_%05d.js" % (index % 97, index)


def write_lcov(path, files, seed, metrics=False):
    """Stream one report over (index, line count) pairs. About four lines in five are hit."""
    rng = random.Random(seed)
    with open(path, "w", encoding="utf-8", newline="\n") as out:
        for index, count in files:
            out.write("SF:%s\n" % source_name(index))
            hits = [int(rng.random() < .8) for _ in range(count)]
            if metrics:
                functions = [(int(rng.random() < .8), line) for line in range(1, count + 1, 10)]
                out.writelines("FN:%d,f%d\n" % (line, line) for _, line in functions)
                out.writelines("FNDA:%d,f%d\n" % row for row in functions)
                out.write("FNF:%d\nFNH:%d\n" % (len(functions), sum(row[0] for row in functions)))
                # A line that did not run reports "-"; a line that ran takes its first outcome.
                branches = [(line, side, "-" if not hits[line - 1] else int(side == 0 or rng.random() < .7))
                            for line in range(1, count + 1, 5) for side in (0, 1)]
                out.writelines("BRDA:%d,0,%d,%s\n" % row for row in branches)
                out.write("BRF:%d\nBRH:%d\n" % (len(branches), sum(row[2] == 1 for row in branches)))
            out.writelines("DA:%d,%d\n" % row for row in enumerate(hits, 1))
            out.write("LF:%d\nLH:%d\nend_of_record\n" % (count, sum(hits)))


def write_policy(folder, name, flags, **gates):
    config = {"schema_version": 1, "project": {"min": "50"},
              "flags": {flag: {"format": "lcov", "reports": reports} for flag, reports in flags.items()}, **gates}
    (folder / (name + ".json")).write_text(json.dumps(config), encoding="utf-8")


def generate_coverage(folder, lines, seed, cases):
    """Reports, policies and matching source files for one size."""
    count = (lines + LINES_PER_FILE - 1) // LINES_PER_FILE
    files = [(n, min(LINES_PER_FILE, lines - n * LINES_PER_FILE)) for n in range(count)]
    for index, size in files:
        path = folder / source_name(index)
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(b"call();\n" * size)
    write_lcov(folder / "one.info", files, seed)
    write_policy(folder, "policy-lines", {"unit": ["one.info"]})
    write_policy(folder, "policy-one-shard", {"unit": ["one.info"]})
    if "compare-lcov" in cases:
        write_lcov(folder / "other.info", files, seed + 1)
    if "policy-metrics" in cases:
        write_lcov(folder / "metrics.info", files, seed, metrics=True)
        write_policy(folder, "policy-metrics", {"unit": ["metrics.info"]},
                     branches={"project": {"min": "50"}}, functions={"project": {"min": "50"}})
    if "policy-flags" in cases:
        names = {"flag%d" % n: ["flag%d.info" % n] for n in range(FLAGS)}
        for n, reports in enumerate(names.values()):
            write_lcov(folder / reports[0], files, seed + 10 + n)
        write_policy(folder, "policy-flags", names)
    if "policy-many-shards" in cases:
        # The same records as one.info, cut at source boundaries: equal work and equal totals.
        sections = (folder / "one.info").open(encoding="utf-8")
        used = min(SHARDS, count)
        shards = [(folder / ("shard%d.info" % n)).open("w", encoding="utf-8", newline="\n") for n in range(used)]
        index = 0
        with sections:
            for line in sections:
                shards[index % used].write(line)
                index += line == "end_of_record\n"
        for shard in shards:
            shard.close()
        write_policy(folder, "policy-many-shards", {"unit": ["shard%d.info" % n for n in range(used)]})


def generate_evidence(folder, runs, seed):
    rng = random.Random(seed)
    names = ["total"] + sorted("flag:f%02d" % n for n in range(SCOPES - 1))
    for n in range(runs):
        scopes = [{"name": name, "unit": "lines", "state": "observed", "covered": rng.randrange(500, 1000),
                   "measured": 1000, "carried_from": None} for name in sorted(names)]
        evidence = {
            "kind": "coverwhy-aggregate-evidence", "schema_version": 1,
            "identity": {"project": "bench", "repository": "bench/repo", "branch": "main",
                         "commit": "%040x" % (n + 1), "run_id": "run-%06d" % n},
            "observed_at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(1_700_000_000 + 3600 * n)),
            "native": {"status": "passed", "exit_code": 0},
            "shards": {"state": "complete", "expected": 1, "received": 1}, "scopes": scopes,
            "policy": {"mode": "strict", "verdict": "pass", "exit_code": 0, "problems": 0, "baseline_commit": None,
                       "checks": {"pass": 1, "fail": 0, "inconclusive": 0, "not_applicable": 0}, "tool_version": "bench"},
            "tests": None,
            "sources": [{"role": "policy-report", "sha256": hashlib.sha256(b"%d" % n).hexdigest(), "bytes": 1000}],
        }
        (folder / ("evidence-%06d.json" % n)).write_text(json.dumps(evidence), encoding="utf-8")


# ------------------------------------------------------------- measurement

class Checkout:
    def __init__(self, text):
        name, equals, path = text.partition("=")
        self.path = Path(path if equals else text).resolve()
        self.name = name if equals else self.path.name
        if not re.fullmatch(r"[A-Za-z0-9._-]{1,40}", self.name):
            raise ValueError("a checkout name needs 1 to 40 letters, digits, '.', '_' or '-'")
        if not (self.path / "coverwhy.py").is_file():
            raise ValueError("not a CoverWhy checkout: %s" % self.path)

    def describe(self):
        digest = hashlib.sha256()
        for path in sorted(self.path.glob("*.py")):
            if not path.name.startswith("test_"):
                digest.update(path.name.encode() + b"\0" + hashlib.sha256(path.read_bytes()).digest())

        def git(*args):
            try:
                result = subprocess.run(["git", "--no-optional-locks", "-C", str(self.path), *args],
                                        capture_output=True, text=True, check=False)
            except OSError:
                return None
            return result.stdout.strip() if result.returncode == 0 else None
        changes = git("status", "--porcelain")
        return {"name": self.name, "commit": git("rev-parse", "HEAD"),
                "modified_or_untracked_files": None if changes is None else len(changes.splitlines()),
                "top_level_modules_sha256": digest.hexdigest()}


def measure(command, env, cwd, output):
    """One new process: wall, CPU, peak memory, exit code, output size and digest."""
    with open(output, "wb") as out, open(str(output) + ".err", "wb") as err:
        start = time.perf_counter()
        process = subprocess.Popen(command, stdin=subprocess.DEVNULL, stdout=out, stderr=err, env=env, cwd=str(cwd))
        _, status, usage = os.wait4(process.pid, 0)
        wall = time.perf_counter() - start
    process.returncode = -os.WTERMSIG(status) if os.WIFSIGNALED(status) else os.WEXITSTATUS(status)
    digest, size = hashlib.sha256(), 0
    with open(output, "rb") as handle:
        for block in iter(lambda: handle.read(1 << 20), b""):
            digest.update(block)
            size += len(block)
    return {"wall_s": wall, "cpu_s": usage.ru_utime + usage.ru_stime,
            "peak_rss_mib": usage.ru_maxrss / (1 << 20 if sys.platform == "darwin" else 1 << 10),
            "exit": process.returncode, "output_bytes": size, "output_sha256": digest.hexdigest()}


class Bench:
    def __init__(self, args, work):
        self.args, self.work, self.failures = args, work, []

    def env(self, checkout):
        # Bytecode goes to the work folder: nothing is written into a checkout.
        kept = {k: v for k, v in os.environ.items() if not k.startswith("PYTHON")}
        return dict(kept, PYTHONPATH=str(checkout.path), PYTHONHASHSEED="0", PYTHONUTF8="1",
                    PYTHONPYCACHEPREFIX=str(self.work / "bytecode" / checkout.name))

    def setup(self, checkout, *args):
        subprocess.run([self.args.python, "-m", "coverwhy_service", *args], env=self.env(checkout), cwd=str(self.work),
                       stdout=subprocess.DEVNULL, stderr=subprocess.PIPE, check=True)

    def store(self, checkout, runs):
        """An empty or filled store made by the checkout itself; not timed."""
        path = self.work / ("%s-%s.db" % (checkout.name, "filled" if runs else "empty"))
        if not path.exists():
            self.setup(checkout, "init", "--db", str(path))
            if runs:
                self.setup(checkout, "ingest", "--db", str(path), *self.evidence())
        return path

    def evidence(self):
        return [str(path) for path in sorted((self.work / "evidence").glob("*.json"))]

    def command(self, case, checkout, folder):
        python = self.args.python
        if case == "compare-lcov":
            return [python, "-m", "coverwhy", "--format", "lcov", "--json", "one.info", "other.info"]
        if case.startswith("policy"):
            return [python, "-m", "coverwhy_policy", "--config", case + ".json", "--commit", COMMIT, "--json"]
        service = [python, "-m", "coverwhy_service"]
        if case == "service-ingest":
            fresh = self.work / (checkout.name + "-ingest.db")
            if fresh.exists():
                fresh.unlink()
            shutil.copyfile(str(self.store(checkout, False)), str(fresh))
            return [*service, "ingest", "--db", str(fresh), *self.evidence()]
        query = ["--db", str(self.store(checkout, True)), "--project", "bench", "--repository", "bench/repo",
                 "--branch", "main", "--limit", "200"]
        if case == "service-query-runs":
            return [*service, "query", "runs", *query]
        return [*service, "query", "history", *query, "--scope", "total"]

    def group(self, cases, checkouts, folder, lines):
        units = [(case, checkout) for case in cases for checkout in checkouts if (checkout.path / NEEDS[case]).is_file()]
        first, runs = {}, {(case, checkout.name): [] for case, checkout in units}

        def once(case, checkout):
            try:
                command = self.command(case, checkout, folder)
            except subprocess.CalledProcessError as error:
                self.failures.append("%s/%s: preparation failed: %s" % (
                    case, checkout.name, error.stderr.decode("utf-8", "replace").strip()[-300:]))
                return None
            result = measure(command, self.env(checkout), folder, self.work / "output")
            if result["exit"] != 0:
                error = (self.work / "output.err").read_text(encoding="utf-8", errors="replace").strip()[-300:]
                self.failures.append("%s/%s: exit %d %s" % (case, checkout.name, result["exit"], error))
            return result
        for case, checkout in units:
            first[case, checkout.name] = once(case, checkout)
        for number in range(self.args.rounds):
            for case, checkout in units if number % 2 == 0 else units[::-1]:
                result = once(case, checkout)
                if result is not None:
                    runs[case, checkout.name].append(result)
        for case in cases:
            yield self.summarize(case, checkouts, lines, first, runs)

    def summarize(self, case, checkouts, lines, first, runs):
        rows = []
        for checkout in checkouts:
            samples = runs.get((case, checkout.name))
            row = {"checkout": checkout.name}
            if samples is None:
                row["status"] = "unsupported"
            elif len(samples) < self.args.rounds or first[case, checkout.name] is None:
                row["status"] = "failed"
            else:
                everything = [first[case, checkout.name], *samples]
                same = len({(s["exit"], s["output_sha256"]) for s in everything}) == 1
                row.update(status="failed" if any(s["exit"] for s in everything) else "ok" if same else "unstable_output",
                           first_process=first[case, checkout.name], rounds=samples,
                           **{"median_" + key: statistics.median(s[key] for s in samples)
                              for key in ("wall_s", "cpu_s", "peak_rss_mib")},
                           min_wall_s=min(s["wall_s"] for s in samples), max_wall_s=max(s["wall_s"] for s in samples),
                           output_bytes=samples[0]["output_bytes"], output_sha256=samples[0]["output_sha256"])
                if row["status"] == "unstable_output":
                    self.failures.append("%s/%s: output differs between rounds" % (case, checkout.name))
            rows.append(row)
        measured = [row for row in rows if row["status"] != "unsupported"]
        comparisons = []
        for row in measured[1:]:
            reference = measured[0]
            valid = reference["status"] == row["status"] == "ok" and reference["output_sha256"] == row["output_sha256"]
            item = {"reference": reference["checkout"], "checkout": row["checkout"], "valid": valid}
            if valid:
                item.update(wall_ratio=row["median_wall_s"] / reference["median_wall_s"],
                            cpu_ratio=row["median_cpu_s"] / reference["median_cpu_s"],
                            peak_rss_ratio=row["median_peak_rss_mib"] / reference["median_peak_rss_mib"],
                            wall_ranges_overlap=row["min_wall_s"] <= reference["max_wall_s"]
                            and reference["min_wall_s"] <= row["max_wall_s"])
            else:
                item["reason"] = ("a run failed or its output was unstable" if "ok" != reference["status"]
                                  or row["status"] != "ok" else "outputs differ")
                self.failures.append("%s: comparison of %s with %s is invalid: %s" % (
                    case, row["checkout"], reference["checkout"], item["reason"]))
            comparisons.append(item)
        return {"case": case, "lines": lines, "checkouts": rows, "comparisons": comparisons}


def profile(bench, checkout, folder, lines, top):
    """Qualitative only: cProfile slows Python calls far more than C code."""
    stats_path = bench.work / "profile"
    command = bench.command("policy-lines", checkout, folder)
    result = measure([command[0], "-m", "cProfile", "-o", str(stats_path), *command[1:]],
                     bench.env(checkout), folder, bench.work / "output")
    if result["exit"] != 0:
        bench.failures.append("profile/%s: exit %d" % (checkout.name, result["exit"]))
        return None
    stats = pstats.Stats(str(stats_path)).stats
    total = sum(row[2] for row in stats.values())
    ranked = sorted(stats.items(), key=lambda item: -item[1][2])[:top]
    return {"checkout": checkout.name, "lines": lines, "functions": [
        {"function": "%s:%d(%s)" % (Path(key[0]).name, key[1], key[2]), "calls": row[1],
         "own_share": round(row[2] / total, 3), "cumulative_share": round(row[3] / total, 3)} for key, row in ranked]}


# ------------------------------------------------------------------ output

def show(result):
    size = "%d lines" % result["lines"] if result["lines"] else "size set by --service-runs"
    print("\n%s (%s)" % (result["case"], size))
    print("  %-12s %9s %9s %9s %9s %9s %12s  %s" % (
        "checkout", "wall s", "min", "max", "CPU s", "RSS MiB", "output B", "output SHA-256"))
    for row in result["checkouts"]:
        if "median_wall_s" not in row:
            print("  %-12s %s" % (row["checkout"], row["status"]))
            continue
        print("  %-12s %9.3f %9.3f %9.3f %9.3f %9.1f %12d  %s%s" % (
            row["checkout"], row["median_wall_s"], row["min_wall_s"], row["max_wall_s"], row["median_cpu_s"],
            row["median_peak_rss_mib"], row["output_bytes"], row["output_sha256"][:16],
            "" if row["status"] == "ok" else "  " + row["status"].upper()))
    for item in result["comparisons"]:
        if item["valid"]:
            print("  %s / %s: wall x%.3f, CPU x%.3f, RSS x%.3f; identical output%s" % (
                item["checkout"], item["reference"], item["wall_ratio"], item["cpu_ratio"], item["peak_rss_ratio"],
                "; wall ranges overlap, no clear difference" if item["wall_ranges_overlap"] else ""))
        else:
            print("  %s / %s: INVALID comparison, %s" % (item["checkout"], item["reference"], item["reason"]))


def positive_list(text):
    values = [int(part) for part in text.split(",")]
    if not values or min(values) < 1:
        raise ValueError
    return values


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("checkouts", nargs="+", metavar="[NAME=]PATH", help="two or more checkouts")
    parser.add_argument("--lines", type=positive_list, default=[100_000, 500_000], help="measured lines per report set")
    parser.add_argument("--rounds", type=int, default=4, help="even number, at least 4 (default: 4)")
    parser.add_argument("--cases", default=",".join(CASES), help="comma-separated subset of: " + ", ".join(CASES))
    parser.add_argument("--service-runs", type=int, default=200, help="evidence files ingested and queried (default: 200)")
    parser.add_argument("--python", default=sys.executable, help="interpreter for every checkout")
    parser.add_argument("--seed", type=int, default=0)
    parser.add_argument("--profile", metavar="NAME", help="also profile policy-lines of this checkout, untimed")
    parser.add_argument("--json", type=Path, help="write all samples to this new file")
    args = parser.parse_args(argv)
    if not hasattr(os, "wait4"):
        parser.error("CPU and peak memory need os.wait4; run this on Linux or macOS")
    try:
        checkouts = [Checkout(text) for text in args.checkouts]
    except ValueError as error:
        parser.error(str(error))
    names = [checkout.name for checkout in checkouts]
    cases = set(args.cases.split(","))
    if len(checkouts) < 2 or len(set(names)) != len(names):
        parser.error("give at least two checkouts with different names (use NAME=PATH)")
    if args.rounds < 4 or args.rounds % 2:
        parser.error("--rounds must be an even number of at least 4")
    if cases - set(CASES) or not 1 <= args.service_runs <= 5000:
        parser.error("unknown case, or --service-runs outside 1..5000")
    if args.profile and (args.profile not in names or not (checkouts[names.index(args.profile)].path / POLICY).is_file()):
        parser.error("--profile must name a checkout that has coverwhy_policy.py")
    if args.json and args.json.exists():
        parser.error("--json file already exists")
    args.python = shutil.which(args.python) or args.python

    import resource
    version = subprocess.run([args.python, "-c", "import platform; print(platform.python_version())"],
                             capture_output=True, text=True, check=True).stdout.strip()
    report = {"schema_version": 1, "kind": "coverwhy-service-benchmark", "python": version,
              "platform": platform.platform(), "cpus": os.cpu_count(), "load_before": os.getloadavg(),
              "rounds": args.rounds, "seed": args.seed, "service_runs": args.service_runs,
              "checkouts": [checkout.describe() for checkout in checkouts], "results": [], "profile": []}
    print("Python %s, %s CPUs, load %.2f before the run" % (version, os.cpu_count(), report["load_before"][0]))
    with tempfile.TemporaryDirectory(prefix="coverwhy-bench-") as temporary:
        bench = Bench(args, Path(temporary).resolve())
        groups = [[case for case in group if case in cases] for group in GROUPS]
        for lines in args.lines:
            if not args.profile and not any(c for group in groups for c in group if not c.startswith("service")):
                break
            folder = bench.work / ("lines-%d" % lines)
            folder.mkdir(exist_ok=True)
            generate_coverage(folder, lines, args.seed, cases)
            for group in groups:
                if group and not group[0].startswith("service"):
                    for result in bench.group(group, checkouts, folder, lines):
                        report["results"].append(result)
                        show(result)
            if args.profile:
                found = profile(bench, checkouts[names.index(args.profile)], folder, lines, 15)
                if found:
                    report["profile"].append(found)
                    print("\ncProfile of policy-lines, %s, %d lines (qualitative)" % (args.profile, lines))
                    for row in found["functions"]:
                        print("  own %5.1f%%  cumulative %5.1f%%  %8d calls  %s" % (
                            100 * row["own_share"], 100 * row["cumulative_share"], row["calls"], row["function"]))
            shutil.rmtree(str(folder))
        if any(case.startswith("service") for case in cases):
            (bench.work / "evidence").mkdir()
            generate_evidence(bench.work / "evidence", args.service_runs, args.seed)
            for group in groups:
                if group and group[0].startswith("service"):
                    for result in bench.group(group, checkouts, bench.work, None):
                        report["results"].append(result)
                        show(result)
    # On Linux a child's peak starts at the size of the process that started it.
    own = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss / (1 << 20 if sys.platform == "darwin" else 1 << 10)
    report.update(load_after=os.getloadavg(), harness_peak_rss_mib=own, failures=list(dict.fromkeys(bench.failures)))
    print("\nHarness peak RSS %.1f MiB: a child value near or below it is not meaningful." % own)
    for failure in dict.fromkeys(bench.failures):
        print("PROBLEM: " + failure)
    if args.json:
        with args.json.open("x", encoding="utf-8") as handle:
            json.dump(report, handle, indent=1)
            handle.write("\n")
    return 1 if bench.failures else 0


if __name__ == "__main__":
    sys.exit(main())
