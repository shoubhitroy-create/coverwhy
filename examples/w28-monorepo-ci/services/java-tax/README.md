# Java / JaCoCo Recipe (`services/java-tax`)

## Offline Availability Status

- `javac` / `java` 21: **available offline** — `TaxCalc.java` and `TaxCalcTest.java` compile and run with zero external jars.
- **JaCoCo coverage instrumentation**: **`unavailable_offline_coverage_tool`** — this offline environment has only Gradle's plugin adapter (`gradle-jacoco-8.8.jar`) and does **not** carry `org.jacoco.agent`, `org.jacoco.cli`, `org.jacoco.core`, `org.jacoco.report`, or a populated Maven/Gradle repository cache (no `~/.m2` cache).
- Because fabricating a coverage report is forbidden, `run_monorepo.py` checks for real JaCoCo runtime jars (`org.jacoco.agent*.jar` / `jacocoagent.jar` and `org.jacoco.cli*.jar` / `jacococli.jar`), runs `javac`/`java` when present, and marks JaCoCo coverage explicitly as `unavailable_offline_coverage_tool` with `report_path: null`.

## Prerequisites to Run JaCoCo Coverage

To collect authentic JaCoCo XML on a runner with cached or online dependencies:

1. **Maven (`pom.xml`)**:
   ```sh
   mvn -B test
   # JUnit XML: target/surefire-reports/TEST-*.xml
   # JaCoCo XML: target/site/jacoco/jacoco.xml
   ```
   (For offline CI, pre-populate `~/.m2/repository` with `maven-surefire-plugin`, `jacoco-maven-plugin`, and `junit-jupiter` and run `mvn -o -B test`.)

2. **Gradle (`build.gradle`)**:
   ```sh
   gradle --no-daemon test jacocoTestReport
   # JUnit XML: build/test-results/test/TEST-*.xml
   # JaCoCo XML: build/reports/jacoco/test/jacocoTestReport.xml
   ```
   (Note: `examples/workflows/jvm.yml` targets published CoverWhy `v0.8.0` Action, which accepts `format: cobertura` only. On W28 source checkouts, `coverwhy_policy.py` and `coverwhy_line_aggregate.py` accept `jacoco` and `jacoco-grouped` directly.)

## Existing Verified JaCoCo Fixtures in This Repository

Do **not** duplicate JaCoCo XML fixtures into this example. Use the existing repository fixtures for offline parser verification:

- `tests/fixtures/branch-evidence/jacoco.jacocoxml` (sources under `tests/fixtures/branch-evidence/src/java/`)
- `tests/fixtures/function-evidence/reports/jacoco.jacocoxml` (sources under `tests/fixtures/function-evidence/src/java/`)
- `tests/fixtures/function-evidence/reports/jacoco-nodebug.jacocoxml` (sources under `tests/fixtures/function-evidence/src/java-nodebug/`)
- `tests/fixtures/cobertura/producers/jacoco-cover2cover.xml` (Cobertura conversion fixture for `v0.8.0` Action compatibility)
- `examples/java-line-adapters/{base,head}/jacoco.xml` (existing line-adapter examples)
- `examples/jacoco-module-lines/` (existing module-lines example)

Note: there is no `tests/fixtures/jacoco/` directory in this repository.

## Status Labels

- `pom.xml` and `build.gradle`: **`hosted_unverified`** / **`unavailable_offline_coverage_tool`** (XML syntax checked for `pom.xml`; not executed against Maven Central or Gradle Plugin Portal offline).
