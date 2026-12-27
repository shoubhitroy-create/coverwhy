# Native Java line adapter controls

Self-authored Java fixture, JDK 21.0.13.1, JaCoCo CLI/agent 0.8.16 and OpenClover 5.1.1 from Maven Central. A genuine Git diff changes two packages with the same basename A.java, an executed partial branch, a covered statement and two missed statements. The candidate source and original native XML reports are preserved. No jars or execution data are required for replay.

JaCoCo uses package and sourcefile identities. Supply project prefix `src` and candidate source root. Native statement and line counters are distinct; the native candidate changed instruction-line evidence is 2 covered of 4. The partial branch has one covered and one missed outcome (not part of that line percentage).

Clover reports absolute paths from the controlled fixture generator; supply the explicit lexical report root `/tmp/diffcover-java-audit/repo` and the actual candidate source root. Native TPC combines statement, method and conditional records. The experimental projection only observes physical lines with statement records, and requires that every recorded statement on the line be executed for the line to be covered. The candidate changed statement-line projection is 2 covered of 4. A genuine separate line 16 contains two statement records (one hit and one missed) plus a condition; that line is not declared covered in this projection. Method and condition-only records are not projected onto line counts.

The producer reports are not simulated; the fixture was generated from native Java tools. This does not establish real-world user adoption or general producer compatibility. JVM report source roots must be mapped explicitly, and native XML grouping with unresolved module identity is advisory only.

Native tools: https://www.jacoco.org/jacoco/trunk/doc/cli.html and https://openclover.org/doc/manual/4.5.0/commandline--xmlreporter.html
