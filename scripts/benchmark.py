#!/usr/bin/env python3
"""Time and measure the peak memory of CoverWhy on generated reports (Linux and macOS).

    python scripts/benchmark.py                          all formats and sizes, median of 3
    python scripts/benchmark.py --only lcov --sizes large
    python scripts/benchmark.py --sizes small --runs 1   quick check

Each input pair is generated from --seed, so a run can be repeated exactly. Sizes
are per file: small 64 KiB, medium 3 MiB, large about 30 MiB (near the 32 MiB
limit of the capped formats). JUnit stops at 100,000 test cases.

The modules next to this folder (or --tree DIR) are copied to a work folder and
run from there, so nothing is written into the repository. Times include Python
startup. Peak memory is the child's ru_maxrss.
"""
import argparse
import hashlib
import json
import os
import platform
import random
import shutil
import statistics
import subprocess
import sys
import tempfile
import time
from pathlib import Path

TARGET = {"small": 64 * 1024, "medium": 3 * 1024 * 1024, "large": 30 * 1024 * 1024}
LINES_PER_FILE = 200
MODULES = ("coverwhy", "pydiff", "baseline", "testhealth", "lcov", "cobertura", "diagnose")


def source_name(index):
    return "src/pkg%03d/sub%02d/module_%05d.py" % (index % 211, index % 13, index)


def hits(rng, count):
    """About four lines in five are covered."""
    return [int(rng.random() < .8) for _ in range(count)]


def write_go(out, size, rng):
    written = out.write("mode: set\n")
    records = index = 0
    while written < size:
        name = "example.com/proj/" + source_name(index)[:-3] + ".go"
        for line, hit in enumerate(hits(rng, LINES_PER_FILE), 1):
            written += out.write("%s:%d.2,%d.30 2 %d\n" % (name, line * 3, line * 3 + 1, hit))
        records += LINES_PER_FILE
        index += 1
    return records


def write_coverage_py(out, size, rng):
    written = out.write('{"meta":{"format":3,"version":"7.10.0","branch_coverage":false},"files":{')
    index = covered_total = missed_total = 0
    while written < size:
        flags = hits(rng, 1000)
        executed = [line for line, hit in enumerate(flags, 1) if hit]
        missing = [line for line, hit in enumerate(flags, 1) if not hit]
        entry = {"executed_lines": executed, "missing_lines": missing, "excluded_lines": [],
                 "summary": {"covered_lines": len(executed), "num_statements": len(flags),
                             "missing_lines": len(missing), "excluded_lines": 0}}
        written += out.write(("," if index else "") + json.dumps(source_name(index)) + ":" + json.dumps(entry))
        covered_total += len(executed)
        missed_total += len(missing)
        index += 1
    out.write('},"totals":{"covered_lines":%d,"num_statements":%d,"missing_lines":%d,"excluded_lines":0}}'
              % (covered_total, covered_total + missed_total, missed_total))
    return covered_total + missed_total


def write_lcov(out, size, rng):
    written = records = index = 0
    while written < size:
        written += out.write("TN:\nSF:%s\n" % source_name(index))
        flags = hits(rng, LINES_PER_FILE)
        for line, hit in enumerate(flags, 1):
            written += out.write("DA:%d,%d\n" % (line, hit))
        written += out.write("LF:%d\nLH:%d\nend_of_record\n" % (LINES_PER_FILE, sum(flags)))
        records += LINES_PER_FILE
        index += 1
    return records


def write_cobertura(out, size, rng):
    written = out.write('<?xml version="1.0" ?>\n<coverage version="7.10.0">\n'
                        '<sources><source>/w</source></sources>\n<packages><package name="p"><classes>\n')
    records = index = 0
    while written < size:
        written += out.write('<class name="m%d" filename="%s" line-rate="0.8"><methods/><lines>\n'
                             % (index, source_name(index)))
        for line, hit in enumerate(hits(rng, LINES_PER_FILE), 1):
            written += out.write('<line number="%d" hits="%d"/>\n' % (line, hit))
        written += out.write("</lines></class>\n")
        records += LINES_PER_FILE
        index += 1
    out.write("</classes></package></packages></coverage>\n")
    return records


def write_junit(out, size, rng):
    cases = min(100_000, max(1, size // 160))
    padding = "x" * max(1, size // cases - 110)
    out.write("<testsuites>\n")
    for first in range(0, cases, 100):
        out.write('<testsuite name="suite%05d">\n' % first)
        for index in range(first, min(first + 100, cases)):
            body = '<failure message="boom"/>' if rng.random() < .01 else ""
            out.write('<testcase classname="pkg.mod%04d.%s" name="test_case_%06d" time="0.%03d">%s</testcase>\n'
                      % (index % 997, padding, index, rng.randrange(1000), body))
        out.write("</testsuite>\n")
    out.write("</testsuites>\n")
    return cases


FORMATS = {"go": (write_go, "out", "coverwhy.py"), "coverage-py": (write_coverage_py, "json", "coverwhy.py"),
           "lcov": (write_lcov, "info", "coverwhy.py"), "cobertura": (write_cobertura, "xml", "coverwhy.py"),
           "junit": (write_junit, "xml", "testhealth.py")}


def measure(command, cwd):
    """Return (wall seconds, CPU seconds, peak RSS in MiB) for one run."""
    with tempfile.TemporaryFile() as errors:
        start = time.perf_counter()
        process = subprocess.Popen(command, cwd=cwd, stdout=subprocess.DEVNULL, stderr=errors)
        _, status, usage = os.wait4(process.pid, 0)
        wall = time.perf_counter() - start
        process.returncode = status >> 8 if os.WIFEXITED(status) else -os.WTERMSIG(status)
        if process.returncode:
            errors.seek(0)
            raise SystemExit(f"{command} exited {process.returncode}: {errors.read()[-600:]!r}")
    # ru_maxrss is in bytes on macOS and in KiB on Linux.
    per_mib = 1024 * 1024 if sys.platform == "darwin" else 1024
    return wall, usage.ru_utime + usage.ru_stime, usage.ru_maxrss / per_mib


def median_of(command, cwd, runs):
    return [statistics.median(column) for column in zip(*(measure(command, cwd) for _ in range(runs)))]


def digest_of(path):
    digest = hashlib.sha256()
    with open(path, "rb") as stream:
        for chunk in iter(lambda: stream.read(1 << 20), b""):
            digest.update(chunk)
    return digest.hexdigest()[:12]


def run(args, work):
    source = work / "src"
    source.mkdir(exist_ok=True)
    for module in MODULES:
        shutil.copy(args.tree / f"{module}.py", source)
    # Compile first so that the first timed run is like the others.
    subprocess.run([sys.executable, "-m", "compileall", "-q", str(source)], check=True,
                   stdout=subprocess.DEVNULL)
    print(f"env: Python {platform.python_version()} | {platform.platform()} | {os.cpu_count()} CPUs | "
          f"runs={args.runs} (median) | seed={args.seed}")
    print("| case | size | input bytes (base+head) | records per file | wall s | CPU s | peak RSS MiB | sha256(base) |")
    print("|---|---|---|---|---|---|---|---|")
    wall, cpu, memory = median_of([sys.executable, "-c", "import coverwhy"], source, args.runs)
    print(f"| import only | - | 0 | 0 | {wall:.3f} | {cpu:.3f} | {memory:.0f} | - |", flush=True)
    for name in args.only.split(","):
        write, extension, tool = FORMATS[name]
        for size in args.sizes.split(","):
            paths, records = [], 0
            for side in ("base", "head"):
                path = work / f"{name}-{size}-{side}.{extension}"
                with open(path, "w", encoding="utf-8", newline="\n") as out:
                    records = write(out, TARGET[size], random.Random(f"{args.seed}:{name}:{size}:{side}"))
                paths.append(path)
            command = [sys.executable, str(source / tool), *map(str, paths)]
            wall, cpu, memory = median_of(command, work, args.runs)
            print(f"| {name} | {size} | {sum(p.stat().st_size for p in paths)} | {records} | {wall:.3f} | "
                  f"{cpu:.3f} | {memory:.0f} | {digest_of(paths[0])} |", flush=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--tree", type=Path, default=Path(__file__).resolve().parents[1],
                        help="folder holding the CoverWhy modules (default: this repository)")
    parser.add_argument("--work-dir", type=Path, help="keep inputs here (default: a temporary folder)")
    parser.add_argument("--only", default=",".join(FORMATS), help="comma-separated formats")
    parser.add_argument("--sizes", default=",".join(TARGET), help="comma-separated sizes")
    parser.add_argument("--runs", type=int, default=3)
    parser.add_argument("--seed", type=int, default=0)
    args = parser.parse_args()
    if not hasattr(os, "wait4"):
        parser.error("peak memory needs os.wait4; run this on Linux or macOS")
    unknown = [n for n in args.only.split(",") if n not in FORMATS]
    unknown += [s for s in args.sizes.split(",") if s not in TARGET]
    if unknown or args.runs < 1:
        parser.error(f"unknown format or size {unknown}, or --runs below 1")
    args.tree = args.tree.resolve()
    if args.work_dir:
        args.work_dir.mkdir(parents=True, exist_ok=True)
        run(args, args.work_dir.resolve())
    else:
        with tempfile.TemporaryDirectory() as work:
            run(args, Path(work))


if __name__ == "__main__":
    main()
