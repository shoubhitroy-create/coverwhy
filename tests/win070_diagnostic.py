"""Small, offline installed-console-script smoke; pass an absolute path to coverwhy(.exe)."""
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile


def verify_diagnostic(coverwhy_path):
    exe = Path(coverwhy_path).resolve(strict=True)
    env = {k: v for k, v in os.environ.items() if k not in ("PYTHONPATH", "PYTHONHOME")}
    with tempfile.TemporaryDirectory() as tmp:
        cwd = Path(tmp) / "reports café 東京"
        cwd.mkdir()
        def invoke(*args, expect=None, encoding=None):
            child_env = env if encoding is None else {**env, "PYTHONIOENCODING": encoding}
            p = subprocess.run([str(exe), *args], cwd=cwd, env=child_env, capture_output=True, timeout=30)
            if expect is not None:
                assert p.returncode == expect, (args, p.returncode, p.stdout[-500:], p.stderr[-500:])
            return p

        def write(name, lines):
            (cwd / name).write_bytes(("\r\n".join(lines) + "\r\n").encode("utf-8"))
            return name

        profile = ["mode: set", "src/app.go:1.1,2.1 1 1", "src/app.go:3.1,4.1 1 0"]
        left, right = (write(name, profile) for name in ("base á.out", "head 部.out"))
        def junit(name, children):
            rows = ['<?xml version="1.0" encoding="UTF-8"?>', '<testsuite name="reports">']
            for test, child in zip(("test_東京", "test_café"), children):
                rows.append(f'<testcase classname="suite" name="{test}">{child}</testcase>')
            return write(name, rows + ['</testsuite>'])

        base = junit("tests before é.xml", ("", ""))
        head = junit("tests after 試.xml", ("<skipped/>", "<failure/>"))
        html = "verdict 結果.html"
        args = (left, right, "--tests", base, head)
        ok = invoke(*args, "--explain", "--json", "--html", html, "--min-coverage", "50", expect=0)
        result = json.loads(ok.stdout)
        assert result["before"] == result["after"] == [1, 2]
        changes = result["test_health"]["changes"]
        assert sorted((c["identity"]["classname"], c["identity"]["name"], c["category"],
                       c["base"]["status"], c["head"]["status"]) for c in changes) == sorted([
            ("suite", "test_東京", "newly_skipped", "passed", "skipped"),
            ("suite", "test_café", "regression", "passed", "failure")])
        d = result["diagnosis"]
        assert (d["code"], d["severity"]) == ("tests_changed_only", "caution")
        assert "do not show what caused" in d["limits"]
        assert "Diagnosis [caution]: " + d["headline"] in (cwd / html).read_text(encoding="utf-8")
        gated = invoke(*args, "--json", "--min-coverage", "50.01", expect=1)
        assert json.loads(gated.stdout)["test_health"]["changes"] == changes
        assert b"Threshold failed:" in gated.stderr
        invalid = invoke("missing coverage.out", right, "--json", expect=2)
        assert not invalid.stdout and b"missing coverage.out" in invalid.stderr
        print("PASS default JSON, HTML, JUnit identities, exits 0/1/2", flush=True)
        utf8 = invoke(*args, "--explain", expect=0, encoding="utf-8").stdout.decode("utf-8")
        assert "Diagnosis [caution]:" in utf8 and ("部" in utf8 or "東京" in utf8)
        print("PASS PYTHONIOENCODING=utf-8 text; Unicode preserved", flush=True)
        plain = invoke(*args, "--explain")
        if plain.returncode:
            # Preserve the genuine CLI traceback, not just an outer assertion.
            sys.stderr.buffer.write(plain.stderr)
            sys.stderr.buffer.flush()
        assert plain.returncode == 0 and b"Diagnosis [caution]:" in plain.stdout
        print("PASS default piped text", flush=True)


if __name__ == "__main__":
    verify_diagnostic(sys.argv[1])
    print("PASS: installed combined diagnostic, exact test identities, HTML/JSON/text, exits 0/1/2")
