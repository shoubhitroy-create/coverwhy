"""One-off, release-pinned black-box QA. No credentials, no package index resolution."""
import hashlib
import json
import os
from pathlib import Path
import platform
import subprocess
import sys
import tempfile
from urllib.request import urlopen
import venv

ROOT = Path(__file__).resolve().parents[1]
HOST = "https://files.pythonhosted.org/packages/"
# Official release files and its declared source build backend, pinned to bytes.
ARTIFACTS = (
    ("96/cd/bd6fb1a923f080ab3e8a591b1754837399e27e4d9a0650a952325bf61970/",
     "coverwhy-0.7.0-py3-none-any.whl", 73814,
     "32d969ab1348144c969ec13f46ab23b06499ee39312dcd94295ef674e55e0360"),
    ("2a/1d/94edf49574ae8bb03b84bd4b2e28cb5b788f800e9038641b05c3842a20c5/",
     "coverwhy-0.7.0.tar.gz", 85455,
     "eb36551bdbf37c15fbc03c7cb8fba942b601cbe96241bbd2834a451293d0c79f"),
    ("a3/dc/17031897dae0efacfea57dfd3a82fdd2a2aeb58e0ff71b77b87e44edc772/",
     "setuptools-80.9.0-py3-none-any.whl", 1201486,
     "062d34222ad13e0cc312a4c02d73f059e86a4acbfbdea8f8f76b28c99f306922"),
)


def fetch(root, spec):
    suffix, name, size, digest = spec
    with urlopen(HOST + suffix + name, timeout=45) as response:
        data = response.read(size + 1)
    assert len(data) == size and hashlib.sha256(data).hexdigest() == digest, name
    path = root / name
    path.write_bytes(data)
    print("verified", name, size, digest, flush=True)
    return path


def run(*args, cwd, code=0):
    env = dict(os.environ)
    for key in ("PYTHONPATH", "PYTHONHOME", "PYTHONOPTIMIZE"):
        env.pop(key, None)
    p = subprocess.run(args, cwd=cwd, env=env, capture_output=True,
                       timeout=120, text=True, encoding="utf-8", errors="replace")
    assert p.returncode == code, (args, p.returncode, p.stderr, p.stdout)
    return p.stdout


def audit(path, builder, cwd):
    env = cwd / "venv"
    venv.EnvBuilder(with_pip=True).create(env)
    scripts = env / ("Scripts" if os.name == "nt" else "bin")
    ext = ".exe" if os.name == "nt" else ""
    python = scripts / ("python" + ext)
    exe = scripts / ("coverwhy" + ext)
    tests = scripts / ("coverwhy-tests" + ext)
    pip = [python, "-I", "-m", "pip", "--isolated", "--disable-pip-version-check",
           "install", "--no-index", "--no-deps", "--no-build-isolation", "--no-cache-dir"]
    if path.name.endswith(".gz"):
        run(*pip, builder, cwd=cwd)
    run(*pip, path, cwd=cwd)
    meta = json.loads(run(python, "-I", "-c", (
        "import coverwhy,json,sys; from importlib.metadata import distribution; "
        "d=distribution('coverwhy'); print(json.dumps([d.version,d.requires,"
        "coverwhy.__file__,sys.prefix]))"), cwd=cwd))
    assert meta[0] == "0.7.0" and not meta[1] and Path(meta[2]).is_relative_to(env)
    assert Path(meta[3]) == env
    assert "0.7.0" in run(exe, "--version", cwd=cwd)
    run(scripts / ("coverwhy-baseline" + ext), "--help", cwd=cwd)
    for a, b, before, after in (
        ("examples/base.out", "examples/head.out", [8, 20], [8, 10]),
        ("examples/python-base.json", "examples/python-head.json", [5, 14], [5, 6]),
        ("tests/fixtures/lcov/dart/dart-run-a.info", "tests/fixtures/lcov/dart/dart-run-b.info", [8, 18], [5, 18]),
        ("tests/fixtures/cobertura/producers/coverlet-tests-a.xml",
         "tests/fixtures/cobertura/producers/coverlet-tests-b.xml", [26, 47], [25, 51]),
    ):
        result = json.loads(run(exe, ROOT / a, ROOT / b, "--json", cwd=cwd))
        assert (result["before"], result["after"]) == (before, after)
    junit = ROOT / "tests/fixtures/junit"
    changes = json.loads(run(tests, junit / "pytest.base.junit", junit / "pytest.head.junit",
                             "--comparable", "--fail-on-regression", "--json", cwd=cwd, code=1))
    counts = changes["change_counts"]
    assert counts["regression"] == counts["newly_skipped"] == 1
    winroots(exe, cwd)
    # Separate process is launched outside checkout; fixtures are public repo samples.
    child = os.environ.copy()
    child.pop("PYTHONPATH", None)
    child.pop("PYTHONHOME", None)
    child["COVERWHY_EXE"] = str(exe)
    print("PASS", path.name, "installed version/provenance, launchers, Go, Python, LCOV, Cobertura and JUnit oracles", flush=True)
    for script in ("win070_cobertura.py", "win070_diagnostic.py"):
        extra = [str(exe)] if script == "win070_diagnostic.py" else []
        subprocess.run([python, "-I", str(ROOT / "tests" / script), *extra], cwd=ROOT,
                       env=child, timeout=120, check=True)
    print("PASS", path.name, platform.platform(), sys.version.split()[0],
          "installed launchers; four format oracles, JUnit, Windows-path and combined-diagnostic checks", flush=True)


def winroots(exe, cwd):
    # LCOV labels are data. Two new roots must not match on identical leaf names.
    old = (r"C:\build\src\café.js", r"\\agent\old share\src\café.js")
    new = (r"D:\build\src\café.js", r"\\agent\new share\src\café.js")
    before, after = (cwd / x for x in ("avant Ω", "après Ω"))
    rel = Path("CI reports") / "résumé.LCOV"
    for directory, labels in ((before, old), (after, new)):
        target = directory / rel
        target.parent.mkdir(parents=True)
        contents = "".join(f"SF:{label}\r\nDA:1,{hit}\r\nend_of_record\r\n"
                           for label, hit in zip(labels, (1, 0)))
        target.write_bytes(contents.encode("utf-8"))
    result = json.loads(run(exe, before, after, "--strict-scope", "--json", cwd=cwd, code=1))
    assert set(result["profiles"]) == {rel.as_posix()}
    pair = result["profiles"][rel.as_posix()]
    assert (pair["before"], pair["after"], result["scope_changed"]) == ([1, 2], [1, 2], True)
    assert {r["file"]: r["scope"] for r in pair["files"]} == {
        **dict.fromkeys(old, "base-only"), **dict.fromkeys(new, "head-only")}


def main():
    if not __debug__:
        raise RuntimeError("QA requires assertions enabled")
    with tempfile.TemporaryDirectory(prefix="coverwhy public QA ") as temp:
        root = Path(temp).resolve()
        wheel, sdist, builder = (fetch(root, spec) for spec in ARTIFACTS)
        failed = []
        for label, artifact in (("wheel", wheel), ("sdist", sdist)):
            print("AUDIT", artifact.name, platform.platform(), sys.version.split()[0], flush=True)
            cwd = root / (label + " fresh install")
            cwd.mkdir()
            try:
                audit(artifact, builder, cwd)
            except (AssertionError, OSError, subprocess.SubprocessError) as error:
                failed.append(artifact.name)
                print("FAIL", artifact.name, str(error), flush=True)
        if failed:
            raise RuntimeError("Published artifact checks failed: " + ", ".join(failed))


if __name__ == "__main__":
    main()
