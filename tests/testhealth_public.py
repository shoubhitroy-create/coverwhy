"""Optional real project compatibility checks in isolated, secret-free CI.

Only the three fixed public repositories and exact commits below are used.
Each comparison checks native-runner counts independently of CoverWhy.
"""
from collections import Counter
import json
import os
from pathlib import Path
import re
import subprocess
import sys
import tempfile

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import testhealth as th  # noqa: E402

PROJECTS = {
    "pflag": ("https://github.com/spf13/pflag.git",
              "a49b7b44fe81a2a60f20561ab9bde09c41a01b8e",
              "e062cfe08ba7bf3cbd5885707f88216b91df9017", "go"),
    "gjson": ("https://github.com/tidwall/gjson.git",
              "20671d808f948b1cc1b49df55f64dd013fc99edc",
              "3a3364cd0856c1f81f8953ee676d74c58d33d7d1", "go"),
    "pluggy": ("https://github.com/pytest-dev/pluggy.git",
               "e4bca5b594d9c25a627961f057388bce8cf21256",
               "0484f3b0ac17c056a1ddcb0edf1cde924146b63f", "python"),
}


def run(args, cwd, env, stdin=None):
    print("+", " ".join(args), flush=True)
    result = subprocess.run(args, cwd=cwd, env=env, input=stdin, capture_output=True, timeout=240)
    if result.returncode:
        raise RuntimeError(f"exit {result.returncode}: "
                           + result.stdout[-2500:].decode(errors="replace")
                           + result.stderr[-2500:].decode(errors="replace"))
    return result.stdout


def checkout(url, sha, root, env):
    root.mkdir()
    run(["git", "init", "-q"], root, env)
    run(["git", "-c", "protocol.file.allow=never", "fetch", "--depth", "1", url, sha], root, env)
    run(["git", "-c", "core.hooksPath=/dev/null", "checkout", "--detach", "FETCH_HEAD"], root, env)
    assert run(["git", "rev-parse", "HEAD"], root, env).decode().strip() == sha


def native_go(root, env, report):
    raw = run(["go", "test", "-count=1", "-json", "./..."], root, env)
    events = [json.loads(row) for row in raw.decode().splitlines()]
    names = {"pass": "passed", "fail": "failure", "skip": "skipped"}
    expected = Counter(names[e["Action"]] for e in events if e.get("Test") and e.get("Action") in names)
    report.write_bytes(run(["go-junit-report", "-parser", "gojson"], root, env, raw))
    return expected


def native_python(root, env, report):
    venv = root.parent / (root.name + "-env")
    run([sys.executable, "-m", "venv", str(venv)], root, env)
    py = str(venv / "bin/python")
    run([py, "-m", "pip", "install", "pytest==8.3.4", "pytest-benchmark==5.1.0", "coverage==7.13.1"], root, env)
    # Install the exact checked-out project (not the dependency's unrelated PyPI release).
    run([py, "-m", "pip", "install", "--no-deps", "."], root, env)
    raw = run([py, "-m", "pytest", "-q", "-o", "junit_family=xunit2",
               "--junitxml=" + str(report), "testing"], root, env)
    lines = raw.decode(errors="replace").splitlines()
    print("\n".join(lines[-8:]))
    summary = next((line for line in reversed(lines) if re.search(r"\b\d+ passed\b", line)), "")
    if not summary:
        raise RuntimeError("cannot verify pytest native terminal summary")
    native = {status: int(n) for n, status in re.findall(r"\b(\d+) (passed|failed|errors?|skipped|xfailed|xpassed)\b", summary)}
    return Counter({"passed": native.get("passed", 0) + native.get("xpassed", 0),
                    "failure": native.get("failed", 0), "error": native.get("error", 0) + native.get("errors", 0),
                    "skipped": native.get("skipped", 0) + native.get("xfailed", 0)})


def main():
    url, base, head, language = PROJECTS[sys.argv[1]]
    with tempfile.TemporaryDirectory(prefix="cw-public-") as tmp:
        work = Path(tmp)
        home = work / "home"
        home.mkdir()
        # Explicitly pass only needed non-secret variables to public code.
        env = {"PATH": os.environ["PATH"], "HOME": str(home), "LANG": "C.UTF-8",
               "GIT_CONFIG_NOSYSTEM": "1", "GIT_TERMINAL_PROMPT": "0",
               "GOTOOLCHAIN": "local", "GOPATH": str(work / "gopath"),
               "GOCACHE": str(work / "gocache"), "PIP_CONFIG_FILE": os.devnull,
               "PYTHONNOUSERSITE": "1"}
        reports = []
        for label, sha in (("base", base), ("head", head)):
            root = work / label
            checkout(url, sha, root, env)
            report = work / (label + ".xml")
            expected = (native_go if language == "go" else native_python)(root, env, report)
            parsed = th.read_report(report)
            actual = Counter(c.status for c in parsed.cases)
            print(json.dumps({"revision": sha, "native_counts": dict(expected), "coverwhy_counts": dict(actual)},
                             sort_keys=True), flush=True)
            assert actual == expected, "native/report outcome count disagreement"
            reports.append(parsed)
        result = th.compare_reports(*reports, base_revision=base, head_revision=head)
        print(json.dumps({"project": sys.argv[1], "scope": result["scope"],
                          "change_counts": result["change_counts"]}, sort_keys=True))
        assert result["scope"]["matched_identities"] > 0
        print("Public project report counts agree with native runner; compatibility demonstration only.")


if __name__ == "__main__":
    if len(sys.argv) != 2 or sys.argv[1] not in PROJECTS:
        raise SystemExit("usage: testhealth_public.py pflag|gjson|pluggy")
    main()
