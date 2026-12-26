# Offline saved evaluation regression review (source preview)

When the headline evaluation score stays unchanged, did individual samples
or task cohorts worsen? Did recorded token counts, charges or latency
change? CoverWhy compares two explicitly selected saved evaluation
inventories without running a model, grader, prompt, test or API.
It does not certify accuracy, statistical significance, fairness, causes,
generalization, or deployment safety.

```sh
python -m coverwhy_eval_changes examples/eval-changes/base.json examples/eval-changes/candidate.jsonl \
  --candidate-format jsonl --same-scope --contract examples/eval-changes/contract.json
```

The controlled synthetic fixture has six paired samples, two cohorts of
three, the same global paired mean 11/20, three score regressions and
three improvements, one pass-to-fail and one fail-to-pass grade, and a
cohort paired mean decline from 4/5 to 7/10. Recorded resource
measurements increase under matching declared accounting. The explicit
global mean bound is within its observations, while individual and
masked-cohort bounds are outside. No model actually ran.

## Explicit saved-result interchange

This is a CoverWhy-specific JSON interchange, **not a native provider
eval-export parser**. Export a selected projection yourself. Do not
include raw prompts, responses, free-form grading messages, credentials
or other unsupported fields.

```json
{
  "schema":"coverwhy-eval-results-v1",
  "dataset":{"id":"evaluation-dataset","revision":"r1","split":"held-out"},
  "evaluation":{
    "model_id":"example-model","model_version":"v1","prompt_version":"p1",
    "grader_version":"rubric-v1","settings_id":"settings-a"
  },
  "scoring":{"minimum":"0","maximum":"1","direction":"higher"},
  "measurement":{
    "tokens":{"tokenizer_id":"example-tokenizer","basis":"recorded-input-output"},
    "cost":{"currency":"USD","basis":"reported-charge"},
    "latency":{"unit":"ms","basis":"end-to-end-recorded"}
  },
  "complete":true,
  "expected_samples":1,
  "samples":[{
    "id":"sample-1","status":"graded","score":"0.8","grade":"pass",
    "cohorts":{"task-family":"example"},
    "resources":{"input_tokens":10,"output_tokens":5,"cost":"0.001","latency":"20"}
  }]
}
```

All root, metadata and sample fields above are required. Use null for
unknown expected sample count, missing individual score/grade and
unavailable measurement accounting contracts; empty objects for
undeclared cohorts/resources. Individual resource values may be omitted
or null. Extra/unsupported fields are rejected rather than guessed.

The --base-format and --candidate-format switches accept JSON or JSONL
with identical semantics. JSONL is one header (the root metadata object
without samples) followed by one complete sample object per physical
line. Blank lines and arbitrary native producer records are unsupported.
Formats are not separate evaluation capabilities.

### Identity and comparable scope

Dataset, revision, split, evaluation and sample IDs are opaque bounded
ASCII labels. Preserve the same sample ID for the same evaluated item
across revisions. Duplicate IDs are ambiguous even when values agree;
their records are excluded from pairing on both sides. A missing ID
is not a failed example or zero score. Expected samples, when supplied,
is the expected distinct ID count. Incomplete receipts, duplicates and
count mismatches prevent complete inventory claims.

Score bounds are exact finite decimal strings, minimum strictly below
maximum, direction higher or lower. Each score must lie within this
scale. No normalization, rounding or cross-scale conversion. Each sample
status is graded, ungraded, error or skipped. A graded record contains
at least one actual score or a recorded binary pass/fail grade; score-only
and grade-only observations remain distinct. Other statuses require both
score and grade null: they are not zero or failed/successful grades.

Only use --same-scope for comparable intended evaluations of the same
dataset, revision, split, score scale/direction and grader/rubric.
The recorded metadata must also match; otherwise paired comparison is
withheld. Model and prompt version changes are recorded variant metadata,
not proof a particular change caused the result. The scope and settings
labels are not independently authenticated.

### Paired results and cohort drift

Scores and binary grades are matched independently when the observations
are present on exact unique paired identities. Directional score
regressions, improvements and equality; pass-to-fail, fail-to-pass and
persistent grades; and unavailable pairs are separately recorded.
Paired means and differences are exact rational numerator/denominator
strings, per-sample deltas are exact Decimal measurements. Snapshot
means describe locally unique scored samples; paired means describe the
same available identities, not a population.

The cohorts map declares exact grouping dimensions and membership labels.
Dimensions can overlap; their counts cannot be summed as unique affected
samples. For each cohort, only unique paired samples with stable exact
membership contribute to matched scores/grades. Missing dimensions,
reassigned/one-sided memberships, duplicates, unequal scope, unscored and
ungraded records and small cohort size remain limitations. The tool
surfaces paired directional declines despite a non-decreasing global
paired mean, not statistical significance or a fairness certification.
The descriptive minimum review floor defaults to three paired scores,
adjustable by the explicit contract, not a statistical sample rule.
Anonymous ordinal groups and up to three original sample positions
support local inspection without raw grouping labels.

### Recorded resource comparisons

Input/output tokens are separate integer producer counts; cost and
latency are nonnegative exact decimal strings. They may describe even a
paired errored/ungraded attempt if actual amounts were recorded. Declared
tokenizer/accounting label, currency/amount basis or latency unit/basis
must be provided for each non-null measurement. Currency is a caller-
declared three-letter uppercase code; timing units are ns, ms or s.
No invented prices, exchange rates or unit conversion.

Resource comparisons require comparable identity/scope, matching
execution settings label, and identical per-field measurement contract.
Changed labels make that resource comparison unavailable. Missing
observations don't become zero. When only some pairs are measured,
partial status, unavailable counts and paired means stay explicit.
The report ranks up to ten recorded increases/decreases independently
per field with input ordinals, never sums unlike units or attributes
the measurement change to a model.

## Optional explicit advisory review contract

```json
{"schema":"coverwhy-eval-review-contract-v1","checks":{
  "max_paired_score_regressions":0,
  "max_paired_grade_regressions":0,
  "max_mean_score_regression":"0.01",
  "max_candidate_ungraded":0,
  "min_paired_scored_samples":10,
  "max_masked_cohort_declines":0,
  "min_cohort_samples":3
}}
```

Select only desired fields; unknown keys are rejected. Min cohort samples
sets the descriptive paired-score floor. Max mean score regression
is the maximum nonnegative directional decline within the declared
scale; it cannot exceed its width. Max candidate ungraded counts uniquely
identified ungraded/errored/skipped candidate records, not score-only
or grade-only graded records (their unavailable components are separately
accounted). Score/grade checks need complete paired identities and the
relevant observations; the masked cohort check additionally needs
complete stable cohort membership and enough observed paired scores.
Candidate ungraded count can be evaluated independently when its own
inventory is complete. Missing required evidence is inconclusive, not
within bounds. All checks are advisory; no policy gate.

## Privacy, bounds and proof limits

Only explicit regular local files, no link/device paths, network,
referenced-file discovery, commands or model execution. Up to 8 MiB
each, 20,000 sample rows per snapshot, bounded JSON depth/structure,
eight grouping dimensions, 1,000 cohort groups, 1,000 changed/unavailable
sample detail rows (with exact omission counts), ten per-resource
increase/decrease rankings and 64 KiB per JSONL record. Numeric strings
allow at most 12 decimal places, magnitude 10^15, token integers up
to 2^53-1, and rational values are exact strings. Malformed JSON,
duplicate keys and unsupported shapes fail closed.

No raw IDs, model/dataset/setting labels, cohort names, producer text,
prompts, responses or paths are rendered. Selected numeric/grade
values, currency/unit and input record ordinals are visible and can
still be private; anonymization is not guaranteed.

Exit 0 means an advisory summary, including outside-bound or incomplete
observations; exit 2 means malformed/unsupported input, invalid args
or ordinary output failure. No default gate or approval. Nothing
writes or changes saved reports. Verification used controlled synthetic
projection examples, not actual models, provider integration, real
production deployment or independent adoption.
