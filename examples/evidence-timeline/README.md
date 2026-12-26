# Five controlled receipt observations

These synthetic run IDs, time labels, revisions and scope describe a
demonstration only. They are not actual Git history, independent use, or
evidence that any real deployment was good. The generic count and
presence series are invented. The two selected PR-health series use
actual local source outputs: the existing synthetic JUnit fixture
compared against itself and its failing candidate.

From the source-preview checkout, the two underlying producer pairs are:

```sh
python -m testhealth \
  examples/diagnosis-demos/05-tests-changed-too/reports/failing-base.junit.xml \
  examples/diagnosis-demos/05-tests-changed-too/reports/failing-base.junit.xml --comparable --json
python -m testhealth \
  examples/diagnosis-demos/05-tests-changed-too/reports/failing-base.junit.xml \
  examples/diagnosis-demos/05-tests-changed-too/reports/failing-head.junit.xml --comparable --json
```

Save each output separately, then use
`python -m coverwhy_pr_health --expect tests --report tests FILE --same-pr-scope --json`
on that controlled pair. The saved PR-health summaries are embedded in the
example receipts. The test series uses the candidate failure/error count
(0 and 1), and a separate recorded review status. These are intentionally
repeated synthetic observations to demonstrate temporal semantics.

```sh
python -m coverwhy_evidence_timeline examples/evidence-timeline/receipts.json --json
```

The result should equal `expected.json`. All four declared observations
have an initial eligible reference at run 1, an unknown or unsupplied
receipt at run 2, a recorded departure at run 3, recorded reference value
again at run 4, and another departure at run 5. The first observed
departure window has one intervening uncompared run. Only run 1 was
explicitly marked known good by the caller; it is an eligible reference
candidate, not a verified safe build. Nothing establishes exact onset,
a fix, recurrence continuity, causal code or CI behavior.
