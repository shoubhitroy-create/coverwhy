# Controlled synthetic saved evaluation observations

No model, grader, prompt, API, or actual historical eval was run to
create these illustrative explicit receipts.

```sh
python -m coverwhy_eval_changes examples/eval-changes/base.json examples/eval-changes/candidate.jsonl \
  --candidate-format jsonl --same-scope --contract examples/eval-changes/contract.json --json
```

The result should match expected.json. The paired overall mean is 11/20
on both sides, but three individual scores fall and three rise. Cohort
one (three matched items) declines from 4/5 to 7/10 while the other
improves from 3/10 to 2/5. One recorded grade moves pass-to-fail and
one fail-to-pass. Reported input/output tokens, USD cost and milliseconds
increase under matching declared settings and accounting labels.
The explicit global mean bound is within the supplied observations while
the selected per-sample and masked cohort bounds are outside. No causal
model inference, fairness/accuracy certification or release gate is implied.
