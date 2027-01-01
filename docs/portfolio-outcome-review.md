# Review repeated JUnit outcome changes with coverage endpoints

The combined portfolio command can now forward the existing project-local
outcome review. Add `--outcome-review` to a normal combined invocation that
selects the same declared project labels in the coverage endpoint inputs and
the separate JUnit manifest.

```sh
coverwhy-portfolio --member api main unit - lines base head api-endpoints.json \
                  --test-manifest project-series.json --same-scope-per-project --outcome-review
```

The option emits combined schema v3 with the standalone outcome-review
result in `junit_window_report`, including its exact project-local identity
counts, evidence exclusions and bounded mixed-outcome details. Combine
`--endpoint-records` with `--outcome-review` for combined schema v4, which
also retains the distinct selected-history JUnit record view. Default calls
without outcome review remain v1, or v2 with endpoint records.

The optional review is the existing standalone [test portfolio outcome
review](local-test-portfolio-preview.md#optional-repeated-outcome-change-review),
not an endpoint comparison of test identities. A repeated-outcome-change
candidate requires sufficient pass/adverse samples within an uninterrupted
known segment; it does not establish confirmed flakiness. The coverage endpoint
report is unchanged, and the separate window's identity slot, times and scope
are never inferred to align with history endpoint commits or run IDs.
The command remains advisory and preserves its incomplete-evidence exit status.
