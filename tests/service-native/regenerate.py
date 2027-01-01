#!/usr/bin/env python3
"""Regenerate the native reports in this directory with real toolchains.

    python3 regenerate.py --work EMPTY_DIR --python VENV_PYTHON --c8 C8_BINARY

Needs git, node, go, cmake, gcc, gcov, lcov, mvn, javac and dotnet on PATH, a
Python with coverage and pytest, and c8. Maven and NuGet download their pinned
packages into EMPTY_DIR. Nothing is simulated: a failing tool stops the run and
leaves the checked-in files alone. The tests never call this script.

Every revision is committed to a throwaway Git repository with fixed identities
and dates, so commit ids and diffs are reproducible. Three substitutions are
made in the outputs, and each is counted per file in manifest.json:
  1. the path of EMPTY_DIR becomes "work", so /abs/dir/repo reads /work/repo
     (Coverlet writes the path without its leading slash, below a "/" source)
  2. the value of an XML hostname="..." attribute becomes localhost
  3. Surefire's <properties> element (user, home, class path, proxy settings)
     becomes <properties/>
"""
import argparse
import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
PYTHON_ONLY = ("inflated", "renamed", "failing")


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    for name in ("--work", "--python", "--c8"):
        parser.add_argument(name, required=True)
    args = parser.parse_args()
    work = Path(args.work).resolve()
    if work.exists() and any(work.iterdir()):
        parser.error("--work must be empty")
    work.mkdir(parents=True, exist_ok=True)
    python, c8 = str(Path(args.python).absolute()), str(Path(args.c8).absolute())
    repo, out = work / "repo", work / "out"
    repo.mkdir()
    env = {**os.environ, "LC_ALL": "C", "TZ": "UTC", "PYTHONPATH": "py", "PYTHONDONTWRITEBYTECODE": "1",
           "GIT_CONFIG_GLOBAL": os.devnull, "GIT_CONFIG_NOSYSTEM": "1", "GOTOOLCHAIN": "local", "GOFLAGS": "-count=1",
           "NUGET_PACKAGES": str(work / "nuget"), "DOTNET_CLI_TELEMETRY_OPTOUT": "1", "DOTNET_NOLOGO": "1",
           "DOTNET_CLI_HOME": str(work / "dotnet-home"), "PYTEST_ADDOPTS": "-p no:cacheprovider"}
    for key in ("GIT_AUTHOR", "GIT_COMMITTER"):
        env.update({key + "_NAME": "fixture", key + "_EMAIL": "fixture@example.invalid",
                    key + "_DATE": "2026-01-01T00:00:00Z"})
    log = []
    shown = {python: "python", c8: "c8"}

    def run(*command, cwd=repo, expect=0, stdout=None, **extra):
        done = subprocess.run(command, check=False, cwd=cwd, env={**env, **extra}, stdout=subprocess.PIPE,
                              stderr=subprocess.STDOUT if stdout is None else None)
        if stdout is not None:
            Path(stdout).write_bytes(done.stdout)
        text = [shown.get(c, c).replace(str(work), "/work") for c in command]
        log.append({"cwd": str(cwd).replace(str(work), "/work"), "exit": done.returncode, "argv": text,
                    **({"env": {k: v.replace(str(work), "/work") for k, v in extra.items()}} if extra else {}),
                    **({"stdout": str(stdout).replace(str(work), "/work")} if stdout else {})})
        if done.returncode != expect:
            sys.exit(f"{command} exited {done.returncode}\n{done.stdout.decode('utf-8', 'replace')}")
        return done.stdout.decode("utf-8", "replace")

    def python_reports(target, exit_code=0):
        # Not a prefix of the combined name: reports combine and delete "NAME.*" files by themselves.
        data = str(work / "shard")
        for shard in ("a", "b"):
            run(python, "-m", "coverage", "run", "--branch", "--source=py/shop", f"--data-file={data}.{shard}",
                "-m", "pytest", "-q", f"--junitxml={target}/junit-{shard}.xml", f"py/tests/test_{shard}.py",
                expect=exit_code if shard == "a" else 0)
            run(python, "-m", "coverage", "json", f"--data-file={data}.{shard}", "-o", f"{target}/shard-{shard}.json")
        full = str(work / "full")
        run(python, "-m", "coverage", "combine", "--keep", f"--data-file={full}", f"{data}.a", f"{data}.b")
        run(python, "-m", "coverage", "json", f"--data-file={full}", "-o", f"{target}/coverage.json")
        run(python, "-m", "coverage", "lcov", f"--data-file={full}", "-o", f"{target}/coverage.lcov")
        run(python, "-m", "coverage", "xml", f"--data-file={full}", "-o", f"{target}/coverage.xml")
        run(python, "-m", "coverage", "report", f"--data-file={full}", stdout=target / "summary.txt")
        run(python, "-m", "coverage", "json", f"--data-file={full}", "--include=py/shop/__init__.py",
            "-o", f"{target}/empty.json")
        for name in ("full", "shard.a", "shard.b"):
            (work / name).unlink()

    def other_reports(revision):
        def folder(name):
            path = out / revision / name
            path.mkdir(parents=True)
            return path

        target = folder("js")
        run(c8, "--include=js/lib/**", f"--temp-directory={work}/v8-{revision}", f"--reports-dir={target}",
            "--reporter=lcovonly", "--reporter=json-summary", "node", "--test", "--test-reporter=junit",
            f"--test-reporter-destination={target}/junit.xml", "js/test/a.test.js", "js/test/b.test.js")

        target = folder("go")
        go = repo / "go"
        run("go", "test", "-covermode=count", f"-coverprofile={target}/cover.out", "./calc", cwd=go)
        run("go", "test", "-covermode=count", f"-coverprofile={target}/shard-a.out", "-run=Clamp", "./calc", cwd=go)
        run("go", "test", "-covermode=count", f"-coverprofile={target}/shard-b.out", "-run=Sum|Sign|Step", "./calc", cwd=go)
        run("go", "test", "-covermode=count", f"-coverprofile={target}/empty.out", "./types", cwd=go)
        run("go", "tool", "cover", f"-func={target}/cover.out", cwd=go, stdout=target / "summary.txt")

        target = folder("c")
        build = work / f"cbuild-{revision}"
        run("cmake", "-S", "c", "-B", str(build))
        run("cmake", "--build", str(build))
        def capture(name):
            run("lcov", "--capture", "--directory", str(build), "--include", "*/c/src/*", "--rc", "branch_coverage=1",
                "--output-file", f"{target}/{name}")

        if revision == "head":  # the same build without the one test that calls the new function
            run("ctest", "--test-dir", str(build), "-E", "reorder")
            capture("uncalled.info")
            run("lcov", "--zerocounters", "--directory", str(build))
        run("ctest", "--test-dir", str(build), "--output-junit", f"{target}/junit.xml")
        objects = str(build / "CMakeFiles/test_stock.dir/src/stock.c.gcda")
        run("gcov", "-r", "-s", str(repo), objects, cwd=target)  # plain text, without branch rows
        (target / "stock.c.gcov").rename(target / "stock.plain.gcov")
        run("gcov", "-b", "-c", "-r", "-s", str(repo), objects, cwd=target, stdout=target / "summary.txt")
        run("gcov", "-b", "-c", "-r", "-s", str(repo), "--json-format", "--stdout", objects, cwd=target,
            stdout=target / "stock.gcov.json")
        capture("stock.info")

        target = folder("java")
        run("mvn", "-B", "-ntp", f"-Dmaven.repo.local={work}/m2", "test", cwd=repo / "java")
        shutil.copy(repo / "java/target/site/jacoco/jacoco.xml", target / "jacoco.xml")
        shutil.copy(repo / "java/target/site/jacoco/jacoco.csv", target / "summary.csv")
        shutil.copy(repo / "java/target/surefire-reports/TEST-com.example.shop.InvoiceTest.xml", target / "junit.xml")

        target = folder("dotnet")
        run("dotnet", "test", "dotnet/Stock.Tests", "--collect:XPlat Code Coverage",
            f"--logger:junit;LogFilePath={target}/junit.xml", f"--results-directory={work}/dotnet-{revision}")
        found = list((work / f"dotnet-{revision}").glob("*/coverage.cobertura.xml"))
        assert len(found) == 1
        shutil.copy(found[0], target / "coverage.cobertura.xml")

    def first(*command, cwd=work, pick=0):
        lines = subprocess.run(command, cwd=cwd, env=env, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                               check=True).stdout.decode().strip().splitlines()
        return lines[pick].strip()

    versions = {
        "python": first(python, "--version"), "coverage.py": first(python, "-c", "import coverage;print(coverage.__version__)"),
        "pytest": first(python, "-c", "import pytest;print(pytest.__version__)"),
        "node": first("node", "--version"), "c8": first(c8, "--version"), "go": first("go", "version"),
        "gcc": first("gcc", "--version"), "gcov": first("gcov", "--version"), "lcov": first("lcov", "--version"),
        "cmake/ctest": first("ctest", "--version"), "javac": first("javac", "--version"),
        "maven": re.sub(r"\x1b\[[0-9;]*m", "", first("mvn", "-B", "--version")), "dotnet-sdk": first("dotnet", "--version"),
        "git": first("git", "--version"),
        "pinned-java": "jacoco 0.8.16, junit-jupiter 5.14.5, surefire 3.6.1 (java/pom.xml)",
        "pinned-dotnet": "coverlet.collector 6.0.4, JunitXml.TestLogger 7.1.0, xunit 2.9.3, "
                         "xunit.runner.visualstudio 3.1.5, Microsoft.NET.Test.Sdk 17.14.1 (Stock.Tests.csproj)",
    }

    run("git", "init", "-q", "-b", "base")
    commits = {}
    for revision in ("base", "head", *PYTHON_ONLY):
        if revision != "base":
            run("git", "checkout", "-q", "-B", revision, "base")
        for name in (["py"] if revision in PYTHON_ONLY else sorted(p.name for p in repo.iterdir() if p.name != ".git")):
            shutil.rmtree(repo / name, ignore_errors=True)
        shutil.copytree(HERE / "src" / revision, repo, dirs_exist_ok=True)
        run("git", "add", "-A")
        run("git", "commit", "-q", "-m", revision)
        commits[revision] = first("git", "rev-parse", "HEAD", cwd=repo)
        (out / revision / "py").mkdir(parents=True)
        if revision != "base":
            run("git", "diff", "--no-color", "--no-ext-diff", "-M", "base", revision,
                stdout=out / revision / "change.diff")
        python_reports(out / revision / "py", 1 if revision == "failing" else 0)
        if revision not in PYTHON_ONLY:
            other_reports(revision)
        run("git", "clean", "-fdxq")

    files = {}
    for path in sorted(p for p in out.rglob("*") if p.is_file()):
        raw = path.read_bytes()
        data, paths = re.subn(re.escape(str(work).strip("/").encode()), b"work", raw)
        data, hosts = re.subn(rb'(\shostname=")[^"]*(")', rb"\1localhost\2", data) if path.suffix == ".xml" else (data, 0)
        properties = 0
        if path.parts[-2:] == ("java", "junit.xml"):
            data, properties = re.subn(rb"<properties>.*?</properties>", b"<properties/>", data, flags=re.DOTALL)
        path.write_bytes(data)
        files["out/" + path.relative_to(out).as_posix()] = {
            "sha256": hashlib.sha256(data).hexdigest(), "raw_sha256": hashlib.sha256(raw).hexdigest(),
            "scrubbed_work_paths": paths, "scrubbed_hostnames": hosts,
            "scrubbed_properties": properties}
    for path in sorted(p for p in (HERE / "src").rglob("*") if p.is_file()):
        files[path.relative_to(HERE).as_posix()] = {"sha256": hashlib.sha256(path.read_bytes()).hexdigest()}
    shutil.rmtree(HERE / "out", ignore_errors=True)
    shutil.copytree(out, HERE / "out")
    manifest = {"kind": "coverwhy-service-native-fixtures", "schema_version": 1, "versions": versions, "commits": commits,
                "missing": {"go-junit": "go test has no JUnit writer and no third-party converter was used"},
                "commands": log, "files": files}
    (HERE / "manifest.json").write_text(json.dumps(manifest, indent=1, sort_keys=True) + "\n", encoding="utf-8")
    return 0


if __name__ == "__main__":
    sys.exit(main())
