# Reproduce a complete local PR review from native tests

One command generates a tiny reviewed Git project and real local reports,
then walks through a developer's local PR review from native test exit to
strict coverage policy, independent saved coverage/test comparisons, short
strict check plan and local Markdown with changed-line navigation. It never
contacts a CI service or uses an external project or credentials.

**Prerequisites:** Python 3.9+, Git, existing local coverage.py and pytest
installations in the Python environment running the example, and the
CoverWhy source checkout. No dependencies are downloaded. The example
executes only its own synthetic fixture. From the checkout:

```sh
python -B examples/local-pr-review/reproduce.py --output ./coverwhy-local-review-demo
```

The output directory must not already exist. The example creates its own
Git module and saves a baseline snapshot (advisory baseline capture only,
not a candidate pass), then commits three successive toy revisions. Each
candidate is compared with the same selected baseline using actual reports
from that revision and the independently selected policy bytes/commit.

| Case | Native test exit | Strict policy exit | Check and local review exit | Why |
|---|---:|---:|---:|---|
| healthy | 0 | 0 | 0 | project and changed-line minimums 100% |
| coverage-regression | 0 | 1 | 1 | project83.33%, patch66.66% below100; `app.py:6` reported uncovered, comment `app.py:5` unmeasured |
| native-regression | 1 | 0 | 1 | actual native test failure despite both coverage gates passing; separately observed JUnit regression |

**The demo exits 0 because these three expected outcomes matched.** Its
ordinary failure cases still exit 1 at the appropriate native, policy and
review steps. The example never converts native failure to a green check.
The unmeasured comment is not automatically uncovered. Source coverage is
only `app.py` in this intentionally tiny fixture, and the reviewed policy
explicitly ignores `test_app.py` to match that declared instrumentation
scope; it is not a recommendation to exclude application source.

## Inspect the evidence

- `summary.json`: actual native/policy/check/review exits, observed coverage
  counts and direct relative paths to each local Markdown and strict plan.
- `reports/<case>/local-review.md`: start here. Read strict outcome first,
  then gate threshold/actual, opt-in local changed locations for the exact
  selected Git revision, and separate coverage/JUnit observations. A native
  test failure remains failure even when both coverage gates pass.
- `reports/<case>/check-plan.json`: original minimized strict check preview,
  not an API call, no published check or merge approval.
- `reports/<case>/coverage.json`, `junit.xml`, `policy.json`,
  `coverage-comparison.json`, `test-comparison.json`: actual native reports
  and saved evaluated/advisory output. `selected-local-evidence.json` records
  the exact selected commit labels, report SHA values and process exits
  before rendering the check/summary. This is a controlled fixture's own
  selection, not independent third-party native provenance.
- `reports/base/` and `base.snapshot.json`: actual baseline evidence;
  `base-policy-advisory.json` is capture-only, not a candidate check.
- `commands/*.command.json`: exact argument arrays and cwd; corresponding
  `.stdout`, `.stderr`, `.exit` record every observed command response.
- `fixture/`: own small local Git project, with all four commits retained;
  it ends at the ordinary native-failure revision. Local changed locations
  refer to the selected immutable head, not necessarily current checkout.

If prerequisites are missing, the example stops before creating the output
folder. If an unexpected command outcome occurs, it leaves the new local
folder and its existing logs for inspection. Choose a new output folder
rather than overwriting. The reproducible example requires source and native
producer tools; the private package candidate also provides the offline
`coverwhy-pr-check-preview` and `coverwhy-pr-local-summary` commands. Follow
[local PR summary](../../docs/pr-local-summary.md) for the input contract,
local coordinate limitations and ordinary evidence-selection workflow, and
[the original check preview](../../docs/pr-check-preview.md) for its strict
result boundaries. No independent adoption, production source completeness,
common report provenance, remote publishing or merge approval is claimed.
