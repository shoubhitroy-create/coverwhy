# Try saved CI logs

These two **synthetic single-job text logs** show what changed without reading an entire CI transcript.
From the repository root, in a checkout containing the experimental log modules:

```sh
python -m coverwhy_logs diagnose examples/ci-logs/candidate.txt
python -m coverwhy_logs compare examples/ci-logs/base.txt examples/ci-logs/candidate.txt --json
```

The newer log contains a Python missing-module marker on line 3 and two pytest failure markers on lines 4 and 5, versus one pytest marker in the older log. Its recorded group spans 8.25 seconds. Two markers do not prove two unique failing tests. Seeing these signals together does not prove the missing module caused the tests to fail, nor does the duration identify a bottleneck.

For your own comparison, export **one job as plain UTF-8 text per file**. Use matching jobs with the same logging settings; do not compare a whole concatenated workflow with a single job. Start with text and check the numbered lines in the original file. Add `--json` for machine consumption. The command reports observations, not success or failure of the original CI job; its own successful exit is not a test gate. It never needs your GitHub token or an upload.
