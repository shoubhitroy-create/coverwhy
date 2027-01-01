# Java — `unavailable_offline_coverage_tool`

Status: **`unavailable_offline_coverage_tool`**

Although OpenJDK 21 (`javac 21.0.13.0.3` / `java 21.0.13.0.3`) is installed on this host,
no offline Java coverage agent or test-runner runtime jars are cached:

- No `org.jacoco.agent` / `jacocoagent.jar`
- No `org.jacoco.cli` / `jacococli.jar` (`org.jacoco.core`, `org.jacoco.report`)
- No Maven repository cache (`~/.m2/repository`) or Gradle cache (`~/.gradle`)
- No JUnit Jupiter / Console Launcher jars (only Gradle's plugin wrapper
  `gradle-jacoco-8.8.jar` and JUnit platform launcher internals inside `/usr/share/gradle-8.8/lib/`)

Per the kit's integrity rules, **no JaCoCo XML or JUnit XML report is fabricated**.
Running `produce.py --language java` explicitly exits non-zero and prints
`unavailable_offline_coverage_tool` unless you use a Maven/Gradle build with cached
JaCoCo and JUnit artifacts.

For saved, read-only Maven/Surefire JUnit examples, see
[`examples/workspace-kits/java/`](../../../workspace-kits/java/).
