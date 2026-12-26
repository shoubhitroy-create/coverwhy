"""Run a real test tool, then check what `coverwhy-tests` says about the reports it wrote.

Run: python tests/triage_native.py pytest|vitest|jest|node|gotestsum|maven|gradle|dotnet [KEEP_DIR]
Three tests fail with one error, one with another, one is skipped, two pass; in the older run nothing fails.
The tools must be installed; package managers fetch only the versions pinned here.
"""
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
import coverwhy_triage as triage  # noqa: E402

SHARED = "no answer from orders-db"


def run(args, cwd, fails=False):
    print("$", " ".join(map(str, args)), flush=True)
    command = [shutil.which(args[0]) or args[0], *map(str, args[1:])]
    done = subprocess.run(command, cwd=cwd, timeout=900, capture_output=True, text=True, encoding="utf-8", errors="replace")
    if (done.returncode != 0) != fails:
        raise SystemExit(f"exit code {done.returncode}\n{done.stdout[-4000:]}\n{done.stderr[-4000:]}")


def write(path, text):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")


def pytest(root, bad):
    write(root / "test_shop.py", f"""import pytest
BAD = {bad}
@pytest.mark.parametrize("n", [1, 2, 3])
def test_order(n):
    if BAD: raise ConnectionError("{SHARED}")
def test_total():
    assert (1 if BAD else 2) == 2
@pytest.mark.skip(reason="needs a browser")
def test_page(): pass
def test_ok(): pass
def test_also_ok(): pass
""")
    run([sys.executable, "-m", "pytest", "-q", "--junitxml=results.xml"], root, bad)
    return root / "results.xml"


JS = """const BAD = %s;
for (const n of [1, 2, 3]) test("order " + n, () => { if (BAD) throw new RangeError("%s"); });
test("total", () => { %s });
test.skip("page", () => {});
test("ok", () => {}); test("also ok", () => {});
"""


def npm(root, *packages):
    write(root / "package.json", '{"private": true}')
    run(["npm", "install", "--no-audit", "--no-fund", "--ignore-scripts", *packages], root)


def vitest(root, bad):
    npm(root, "vitest@3.2.4")
    write(root / "shop.test.mjs", 'import { test, expect } from "vitest";\n' + JS % (str(bad).lower(), SHARED, "expect(BAD ? 1 : 2).toBe(2)"))
    run(["npx", "vitest", "run", "--reporter=junit", "--outputFile=results.xml"], root, bad)
    return root / "results.xml"


def jest(root, bad):
    npm(root, "jest@30.2.0", "jest-junit@16.0.0")
    write(root / "shop.test.js", JS % (str(bad).lower(), SHARED, "expect(BAD ? 1 : 2).toBe(2)"))
    run(["npx", "jest", "--reporters=jest-junit"], root, bad)
    return root / "junit.xml"


def node(root, bad):
    write(root / "shop.test.js", 'const test = require("node:test"); const assert = require("node:assert");\n'
          + JS % (str(bad).lower(), SHARED, "assert.strictEqual(BAD ? 1 : 2, 2)"))
    run(["node", "--test", "--test-reporter=junit", "--test-reporter-destination=results.xml"], root, bad)
    return root / "results.xml"


def gotestsum(root, bad):
    write(root / "go.mod", "module example.org/shop\n\ngo 1.21\n")
    write(root / "shop_test.go", f"""package shop
import "testing"
const bad = {str(bad).lower()}
func order(t *testing.T) {{ t.Helper(); t.Log("connecting"); if bad {{ t.Fatal("{SHARED}") }} }}
func TestOrder1(t *testing.T) {{ order(t) }}
func TestOrder2(t *testing.T) {{ order(t) }}
func TestOrder3(t *testing.T) {{ order(t) }}
func TestTotal(t *testing.T) {{ if bad {{ t.Errorf("got %d want %d", 1, 2) }} }}
func TestPage(t *testing.T) {{ t.Skip("needs a browser") }}
func TestOK(t *testing.T) {{}}
func TestAlsoOK(t *testing.T) {{}}
""")
    run(["gotestsum", "--junitfile", "results.xml", "./..."], root, bad)
    return root / "results.xml"


def java(root, bad):
    write(root / "src/test/java/shop/OrderTest.java", f"""package shop;
import org.junit.jupiter.api.*;
class OrderTest {{
  static final boolean BAD = {str(bad).lower()};
  void order() {{ if (BAD) throw new IllegalStateException("{SHARED}"); }}
  @Test void order1() {{ order(); }} @Test void order2() {{ order(); }} @Test void order3() {{ order(); }}
  @Test @Disabled("needs a browser") void page() {{}}
}}
""")
    write(root / "src/test/java/shop/TotalTest.java", f"""package shop;
import org.junit.jupiter.api.*;
class TotalTest {{
  @Test void total() {{ Assertions.assertEquals(2, {1 if bad else 2}); }}
  @Test void ok() {{}} @Test void alsoOk() {{}}
}}
""")


def maven(root, bad):
    java(root, bad)
    write(root / "pom.xml", """<project xmlns="http://maven.apache.org/POM/4.0.0"><modelVersion>4.0.0</modelVersion>
<groupId>example</groupId><artifactId>shop</artifactId><version>1</version>
<properties><maven.compiler.source>17</maven.compiler.source><maven.compiler.target>17</maven.compiler.target>
<project.build.sourceEncoding>UTF-8</project.build.sourceEncoding></properties>
<dependencies><dependency><groupId>org.junit.jupiter</groupId><artifactId>junit-jupiter</artifactId><version>5.10.2</version><scope>test</scope></dependency></dependencies>
<build><plugins><plugin><groupId>org.apache.maven.plugins</groupId><artifactId>maven-surefire-plugin</artifactId><version>3.5.2</version></plugin></plugins></build></project>
""")
    run(["mvn", "-q", "-B", "test"], root, bad)
    return root / "target/surefire-reports"


def gradle(root, bad):
    java(root, bad)
    write(root / "settings.gradle", 'rootProject.name = "shop"\n')
    write(root / "build.gradle", """plugins { id 'java' }
repositories { mavenCentral() }
dependencies { testImplementation 'org.junit.jupiter:junit-jupiter:5.10.2'; testRuntimeOnly 'org.junit.platform:junit-platform-launcher:1.10.2' }
test { useJUnitPlatform() }
""")
    run(["gradle", "-q", "--no-daemon", "test"], root, bad)
    return root / "build/test-results/test"


def dotnet(root, bad):
    write(root / "shop.csproj", """<Project Sdk="Microsoft.NET.Sdk"><PropertyGroup><TargetFramework>net8.0</TargetFramework></PropertyGroup><ItemGroup>
<PackageReference Include="Microsoft.NET.Test.Sdk" Version="17.11.1" /><PackageReference Include="xunit" Version="2.9.2" />
<PackageReference Include="xunit.runner.visualstudio" Version="2.8.2" /><PackageReference Include="JunitXml.TestLogger" Version="4.1.0" />
</ItemGroup></Project>
""")
    write(root / "ShopTests.cs", f"""using System; using Xunit;
public class ShopTests {{
  static readonly bool Bad = {str(bad).lower()};
  void Order() {{ if (Bad) throw new InvalidOperationException("{SHARED}"); }}
  [Fact] public void Order1() => Order(); [Fact] public void Order2() => Order(); [Fact] public void Order3() => Order();
  [Fact] public void Total() => Assert.Equal(2, Bad ? 1 : 2);
  [Fact(Skip = "needs a browser")] public void Page() {{ }}
  [Fact] public void Ok() {{ }} [Fact] public void AlsoOk() {{ }}
}}
""")
    run(["dotnet", "test", "--logger", f"junit;LogFilePath={root / 'results.xml'}"], root, bad)
    return root / "results.xml"


PRODUCERS = {f.__name__: f for f in (pytest, vitest, jest, node, gotestsum, maven, gradle, dotnet)}


def main():
    producer = sys.argv[1] if len(sys.argv) > 1 else ""
    if producer not in PRODUCERS:
        raise SystemExit("usage: triage_native.py " + "|".join(PRODUCERS) + " [KEEP_DIR]")
    with tempfile.TemporaryDirectory() as folder:
        # Node writes the full path of each test file, and the two runs are in two folders.
        folder = os.path.realpath(folder)
        paths = []
        for side, bad in (("old", False), ("new", True)):
            root = Path(folder, side)
            root.mkdir()
            paths.append(PRODUCERS[producer](root, bad))
        if len(sys.argv) > 2:
            for side, path in zip(("old", "new"), paths):
                target = Path(sys.argv[2], f"{producer}.{side}")
                target.mkdir(parents=True, exist_ok=True)
                for file in sorted(path.glob("*.xml")) if path.is_dir() else [path]:
                    shutil.copy(file, target / file.name)
        old, new = (triage.read_run(path, file_root=str(Path(folder, side)) if os.name == "posix" else None)
                    for side, path in zip(("old", "new"), paths))
        one, two = triage.diagnose_run(new), triage.compare_runs(old, new)
        if os.environ.get("CI"):
            # Real reports, so that the log shows exactly what each tool writes.
            for file in sorted(paths[1].glob("*.xml")) if paths[1].is_dir() else [paths[1]]:
                print(f"--- {file.name}\n{file.read_text(encoding='utf-8')[:12000]}")
    print(json.dumps({"one": one["headline"], "groups": [[c["count"], c["kind"], c["signature"]] for c in one["clusters"]],
                      "complete": one["completeness"], "two": two["headline"], "counts": two["counts"], "skips": [s["reason"] for s in one["skips"]]}, indent=1))
    counts = one["counts"]
    assert (counts["tests"], counts["passed"], counts["failed"] + counts["errors"], counts["skipped"], counts["unknown"]) == (7, 2, 4, 1, 0), counts
    assert [c["count"] for c in one["clusters"]] == [3, 1], one["clusters"]
    assert SHARED in one["clusters"][0]["signature"]
    # Node writes no totals; every other tool here must match its own.
    assert one["completeness"]["status"] == ("not_declared" if producer == "node" else "consistent"), one["completeness"]
    assert (two["status"], two["matched"]) == ("worse", 7), two["counts"]
    assert {k: v for k, v in two["counts"].items() if v} == {"newly_failing": 4}, two["counts"]
    assert [c["count"] for c in two["new_failure_groups"]] == [3, 1]
    if producer not in ("vitest", "jest", "node", "gradle", "dotnet"):  # these write no skip reason
        assert "needs a browser" in one["skips"][0]["reason"], one["skips"]
    summary = os.environ.get("GITHUB_STEP_SUMMARY")
    if summary:
        import coverwhy_tests_cli
        with open(summary, "a", encoding="utf-8") as out:
            print(coverwhy_tests_cli.render(two, markdown=True), file=out)
    print(f"{producer}: report understood")


if __name__ == "__main__":
    main()
