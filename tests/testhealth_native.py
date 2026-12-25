"""Generate genuine synthetic baseline/candidate reports using installed runners.

Run: python tests/testhealth_native.py node|python|java|go
Run in a dedicated environment; this script never installs software.
"""
from pathlib import Path
import json
import subprocess
import sys
import tempfile
import textwrap

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
import testhealth as th  # noqa: E402


def write(path, contents):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(textwrap.dedent(contents).lstrip(), encoding="utf-8")


def run(command, cwd, expected=(0,), stdin=None):
    print("+", " ".join(command), flush=True)
    result = subprocess.run(command, cwd=cwd, input=stdin, capture_output=True, timeout=180)
    if result.returncode not in expected:
        raise RuntimeError(f"exit {result.returncode} not in {expected}: "
                           + result.stdout[-3000:].decode(errors="replace")
                           + result.stderr[-3000:].decode(errors="replace"))
    return result.stdout


def node_report(root, head):
    root.mkdir()
    write(root / "health.test.mjs", f"""
        import {{test}} from 'node:test';
        import assert from 'node:assert/strict';
        test('regression', () => assert.equal(1, {2 if head else 1}));
        test('skip', {{skip: {str(head).lower()}}}, () => {{}});
        test('{ 'new' if head else 'removed'}', () => {{}});
        test('slow', async () => {{ await new Promise(r => setTimeout(r, {750 if head else 150})); }});
    """)
    out = run(["node", "--test", "--test-reporter=junit", "health.test.mjs"], root, (1,) if head else (0,))
    report = root / "result.xml"
    report.write_bytes(out)
    return th.read_report(report, file_root=str(root))


def python_report(root, head):
    root.mkdir()
    write(root / "test_health.py", f"""
        import time
        import pytest

        def test_regression():
            assert {2 if head else 1} == 1

        def test_recovered():
            assert {1 if head else 2} == 1

        @pytest.mark.skipif({head}, reason="controlled skip")
        def test_skip():
            pass

        @pytest.fixture
        def setup():
            if {head}:
                raise RuntimeError("controlled setup error")

        def test_setup(setup):
            pass

        def test_{'new' if head else 'removed'}():
            pass

        def test_slow():
            time.sleep({0.75 if head else 0.15})

        @pytest.mark.parametrize("value", [1, 2])
        def test_param(value):
            assert value > 0
    """)
    run([sys.executable, "-m", "pytest", "-q", "-o", "junit_family=xunit2",
         "--junitxml=result.xml", "test_health.py"], root, (1,))
    return th.read_report(root / "result.xml")


def java_report(root, head):
    root.mkdir()
    write(root / "pom.xml", """
        <project xmlns="http://maven.apache.org/POM/4.0.0">
          <modelVersion>4.0.0</modelVersion>
          <groupId>demo</groupId><artifactId>health</artifactId><version>1</version>
          <properties><maven.compiler.source>8</maven.compiler.source><maven.compiler.target>8</maven.compiler.target></properties>
          <dependencies><dependency><groupId>junit</groupId><artifactId>junit</artifactId><version>4.13.2</version><scope>test</scope></dependency></dependencies>
          <build><plugins>
            <plugin><groupId>org.apache.maven.plugins</groupId><artifactId>maven-compiler-plugin</artifactId><version>3.13.0</version></plugin>
            <plugin><groupId>org.apache.maven.plugins</groupId><artifactId>maven-surefire-plugin</artifactId><version>3.5.2</version></plugin>
          </plugins></build>
        </project>
    """)
    write(root / "src/test/java/demo/HealthTest.java", f"""
        package demo;
        import org.junit.Test;
        import org.junit.Ignore;
        import static org.junit.Assert.assertEquals;
        public class HealthTest {{
            @Test public void regression() {{ assertEquals(1, {2 if head else 1}); }}
            {'@Ignore' if head else ''} @Test public void skip() {{}}
            @Test public void {'newTest' if head else 'removed'}() {{}}
            @Test public void slow() throws Exception {{ Thread.sleep({750 if head else 150}); }}
        }}
    """)
    out = run(["mvn", "-B", "-q", "test"], root, (1,) if head else (0,))
    report = root / "target/surefire-reports/TEST-demo.HealthTest.xml"
    if not report.is_file():
        # Head runs expect exit 1, which a build/resolution failure also returns.
        raise RuntimeError("Maven produced no Surefire report: " + out[-3000:].decode(errors="replace"))
    return th.read_report(report)


def go_report(root, head):
    root.mkdir()
    write(root / "go.mod", "module example.org/testhealth\n\ngo 1.22\n")
    write(root / "health_test.go", f"""
        package health
        import ("testing"; "time")
        func TestRegression(t *testing.T) {{ {'t.Fatal("controlled failure")' if head else ''} }}
        func TestSkip(t *testing.T) {{ {'t.Skip("controlled skip")' if head else ''} }}
        func Test{'New' if head else 'Removed'}(t *testing.T) {{}}
        func TestSlow(t *testing.T) {{ time.Sleep({750 if head else 150} * time.Millisecond) }}
    """)
    raw = run(["go", "test", "-count=1", "-json", "./..."], root, (1,) if head else (0,))
    report = root / "result.xml"
    report.write_bytes(run(["go-junit-report", "-parser", "gojson"], root, stdin=raw))
    return th.read_report(report)


def check(producer):
    generate = {"node": node_report, "python": python_report, "java": java_report, "go": go_report}[producer]
    with tempfile.TemporaryDirectory(prefix="coverwhy-test-health-") as tmp:
        root = Path(tmp)
        before, after = generate(root / "base", False), generate(root / "head", True)
        r = th.compare_reports(before, after, comparable=True, comparable_timing=True)
        baseline, candidate = r["baseline"]["outcomes"], r["candidate"]["outcomes"]
        expected_before = {"passed": 7, "failure": 1, "error": 0, "skipped": 0, "unknown": 0} if producer == "python" else {
            "passed": 4, "failure": 0, "error": 0, "skipped": 0, "unknown": 0}
        expected_after = {"passed": 5, "failure": 1, "error": 1, "skipped": 1, "unknown": 0} if producer == "python" else {
            "passed": 2, "failure": 1, "error": 0, "skipped": 1, "unknown": 0}
        print(json.dumps(r, indent=2, sort_keys=True))
        assert baseline == expected_before, baseline
        assert candidate == expected_after, candidate
        assert r["change_counts"]["regression"] == (2 if producer == "python" else 1), r["change_counts"]
        assert r["change_counts"]["recovered"] == (1 if producer == "python" else 0)
        assert r["change_counts"]["newly_skipped"] == 1
        assert r["change_counts"]["baseline_only"] == 1
        assert r["change_counts"]["candidate_only"] == 1
        assert r["change_counts"]["ambiguous_identity"] == 0
        assert r["presence"]["newly_absent_identities"] == r["presence"]["new_identities"] == 1
        assert r["possible_identity_changes"] == [], r["possible_identity_changes"]
        for side in (r["baseline"], r["candidate"]):
            assert side["executed_records"] == side["records"] - side["outcomes"]["skipped"], side
            assert side["duplicate_records"] == side["retry_marked_records"] == 0, side
        assert any(row["category"] == "slower" and row["identity"]["name"].lower() in ("slow", "test_slow", "testslow")
                   for row in r["timing"]["changes"]), r["timing"]
        assert th.gate_result(r, fail_on_regression=True)[0] == 1
        report_path = "target/surefire-reports/TEST-demo.HealthTest.xml" if producer == "java" else "result.xml"
        args = [sys.executable, str(ROOT / "testhealth.py"), str(root / "base" / report_path),
                str(root / "head" / report_path), "--json", "--comparable", "--comparable-timing",
                "--fail-on-regression"]
        if producer == "node":
            args += ["--base-file-root", str(root / "base"), "--head-file-root", str(root / "head")]
        cli = json.loads(run(args, root, (1,)))
        assert cli.pop("decision")["exit_code"] == 1
        assert cli == r, "native CLI/API report mismatch"
        print(f"Native {producer} report and independent expected-result checks passed.")


if __name__ == "__main__":
    if len(sys.argv) != 2 or sys.argv[1] not in ("node", "python", "java", "go"):
        raise SystemExit("usage: testhealth_native.py node|python|java|go")
    check(sys.argv[1])
