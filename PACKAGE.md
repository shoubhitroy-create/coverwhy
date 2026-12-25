# CoverWhy

Your coverage report went from 40% to 80%. Did more code get tested?
If both reports show eight covered statements, the number went up because less code was measured. CoverWhy shows the counts and which files moved, so you can decide what to check next.

Compare two saved reports locally, with Python 3.9 or newer and no runtime dependencies:

```sh
coverwhy base.out head.out --explain
coverwhy previous/lcov.info current/lcov.info --explain
coverwhy baseline.cobertura.xml current.cobertura.xml --tests old-tests.xml new-tests.xml
```

Use two reports of the **same format** from comparable runs. Go coverprofiles measure statements; coverage.py JSON, LCOV and Cobertura measure lines. LCOV branch or function numbers do not become line coverage. The optional JUnit comparison tells you which test records appeared in only one report, failed, or became skipped. A change in coverage and a skipped test can occur together without one proving the other. Test results are advisory and do not override a coverage gate.

For reproducible examples, [open the walkthroughs](https://github.com/shoubhitroy-create/coverwhy/tree/v0.7.0/examples/diagnosis-demos). If you prefer not to install anything, [try the sample in your browser](https://shoubhitroy-create.github.io/coverwhy/). The comparisons are local; no tokens, source uploads, or service registration are required.
