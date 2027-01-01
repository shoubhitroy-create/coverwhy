# Local test analytics dashboard (source-only preview)

Produce a saved JSON export with the separate local test analytics preview:
```sh
python -m coverwhy_test_analytics --same-scope old.xml next.xml --json > analytics.json
python -m coverwhy_test_analytics_dashboard analytics.json --output test-analytics.html
```
The analytics command sees only the report slots you explicitly supply; it
cannot infer an omitted expected run from coverage history or CI. If a report
is known to be missing, retain its position using its absent local pathname,
rather than silently joining adjacent observations:

```sh
python -m coverwhy_test_analytics --same-scope old.xml missing.xml next.xml --json > with-gap.json
python -m coverwhy_test_analytics_dashboard with-gap.json --output with-gap.html
```

Here `missing.xml` is deliberately the unavailable report path, not an
empty or fabricated XML report. The slot is unavailable and breaks
longitudinal alternation and continuous timing evidence. If the missing
run is never supplied, the export cannot know it existed.

Open the new HTML file locally. This view consumes only the exact v1 saved
analytics JSON; existing destinations are not overwritten. It is separate from
the coverage history/team dashboard, does not combine projects or execution
windows, and does not rerun tests. No HTML/script input, server, upload, account
or runtime network dependency. Test and suite numbers are local to the export;
report paths, names, free-form diagnostic strings and source text are not
embedded. Counts and durations may still be sensitive: review before sharing.

Report slots show raw saved record counts (even duplicate slots), not independent
executions. Duplicate copies do not contribute statistical samples. Per-test
adverse/known counts exclude uncertainty; skipped, missing, partial, unavailable,
unknown, ambiguous, retry and duplicate states are not passed evidence.
Alternation and recurrence are candidates, not proof of flakiness. Duration
samples are positive passing records only; zero and missing durations are
separate; p95 requires 20 positive samples. Suite durations pool test-record
observations, not suite wall-clock time. Counts are labeled by evidence family;
omitted rows and missing evidence remain explicit. No fabricated green verdict.

Schema, structural/count consistency and basic candidate invariants are checked;
the saved quantile and timing estimates cannot be independently reconstructed
from aggregate JSON alone. Caller scope/order, whole-run completeness,
timestamps and provenance are unverified. The exported HTML is static and has
no authentication or access control. The source preview is not a published
entry point.
