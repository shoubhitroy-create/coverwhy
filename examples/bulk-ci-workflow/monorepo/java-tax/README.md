# java-tax (Offline JaCoCo Note)

`java-tax` is included in layout discovery (`pom.xml` and `build.gradle`) to
exercise multi-language monorepo detection. Generating a real JaCoCo XML report
requires cached JaCoCo / JUnit JARs in the local Maven or Gradle cache. In
strict offline environments without cached artifacts, `run.sh` honestly marks
`java-tax` as `unavailable` rather than downloading dependencies or fabricating
a JaCoCo report.
