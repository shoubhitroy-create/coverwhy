# Explain a coverage change in CI (unreleased)

Needs the proposed v0.7.0; the published 0.6.3 has neither flag.

Run this after both reports exist. It is advisory unless you also set a threshold.

```sh
coverwhy base/lcov.info head/lcov.info --explain \
  --tests base/junit.xml head/junit.xml
```

The output contains names taken from the reports, so print it to the job log rather than appending it to the step summary as Markdown. The bundled Action writes an escaped summary itself.

Two cases worth checking before trusting the percentage, with reproducible files in the repository:

| Scenario | Files | What to check |
| --- | --- | --- |
| Test runner upgrade changes what is measured | `tests/scenarios/runner-upgrade/` | Tool versions and instrumentation settings |
| A CI shard did not upload | `tests/scenarios/missing-shard/` | Artifact list and test record counts |

The counts cannot establish either cause. In the upgrade example the measured total changes, which is a clue. In the missing-shard example it stays at 14 and only the covered lines fall, so only the test records give it away.
