# Review selected job coverage locally

This source-only example requires Python 3.9+ and the matching CoverWhy
checkout. It is not an installed executable or a strict CI gate. It saves no
new files or state, makes no uploads, and does not establish execution
provenance. Unlike discovery, the required job list is the caller's
independent selection.

Prepare a JSON manifest with `schema_version: 1`, `expected_jobs` (an array
of distinct required names), `jobs` (mapping the same names to individual
reports), and optional `path_fixes` as documented for the policy parser.
For example, a manifest for two complementary coverage.py exports has this
shape (replace every placeholder digest with the actual independently
retained SHA-256 for that selected artifact or measurement configuration):

```json
{
  "schema_version": 1,
  "expected_jobs": ["linux-a", "linux-b"],
  "jobs": {
    "linux-a": {
      "report": "a.json",
      "format": "coverage-py",
      "sha256": "<retained report SHA-256>",
      "configuration": "<retained measurement configuration SHA-256>",
      "sources": {"calc.py": "<retained raw source SHA-256>"}
    },
    "linux-b": {
      "report": "b.json",
      "format": "coverage-py",
      "sha256": "<retained report SHA-256>",
      "configuration": "<same retained measurement configuration SHA-256>",
      "sources": {"calc.py": "<same retained raw source SHA-256>"}
    }
  }
}
```

Report paths are relative to the manifest file (or explicit absolute paths).
Source paths in each job are normalized relative to the given source root.
Configuration digests identify the caller's selected producer and settings,
not proof that the report was produced with them. Retain these references
alongside actual job artifacts. Do not remove a missing expected job to
manufacture a complete inventory.

From the matching checkout:

```sh
python examples/selected-job-aggregate/review.py --manifest /path/to/jobs.json --source-root /path/to/project
python examples/selected-job-aggregate/review.py --manifest /path/to/jobs.json --source-root /path/to/project --json
```

A controlled example in which both Python jobs cover 3/4 measured lines,
one different outcome each, produces:

```text
Selected local jobs: observed coverage, not a gate or execution proof
coverage-py: lines 4/4 (100.00%)
  branches: 2/2 (100.00%)
  function entries: not available
Combined line-only subset: 4/4 (100.00%)
Compatible overlapping source paths: calc.py
```

Go statement counts appear in their own unit partition and are excluded from
the line-only total. A per-format branch or function statistic that is
unavailable is not zero. A missing or mismatching ordinary selected job
returns exit 2 and prints no partial aggregate; a successful observation
returns exit 0, not a policy verdict. Preserve native test exits separately.
For more information see [line aggregate preview](../../docs/line-aggregate-preview.md)
and the [local sharded workflow](../../docs/local-sharded-ci-journey.md).

For a developer acceptance replay with local coverage.py and Go available,
set `CW_JOB_GO` to the chosen local Go executable and run
`python -m unittest -v test_coverwhy_selected_job_review_example`.
This test generates fresh native reports for a small temporary Python and Go
project, checks observations and ordinary missing-job behavior, and cleans up
the temporary project. It does not require external downloads.

## Record a manifest from your own known local artifacts

Instead of filling in every digest manually, write a collection plan before
collecting reports. The expected job list stays explicit. After the selected
jobs finish, capture the known local report, measurement-settings file and
selected source bytes into a new review manifest. For example:

```json
{
  "schema_version": 1,
  "expected_jobs": ["linux-a", "linux-b"],
  "jobs": {
    "linux-a": {
      "report": "a.json",
      "format": "coverage-py",
      "configuration_file": "python-coverage-settings.txt",
      "sources": ["calc.py"]
    },
    "linux-b": {
      "report": "b.json",
      "format": "coverage-py",
      "configuration_file": "python-coverage-settings.txt",
      "sources": ["calc.py"]
    }
  }
}
```

The configuration file is a caller-maintained, exact record of the selected
producer and measurement settings, e.g. the coverage.py version and
`coverage run --branch --include=calc.py`. Use the same exact settings file
for jobs that intentionally measure compatible identities. Report and
configuration-file paths are relative to the collection plan; source
paths are normalized repository-relative paths. The optional `path_fixes`
field is copied into the review manifest, for example for a Go module.
Explicitly list independent expected jobs and source paths; nothing is
discovered automatically.

```sh
python examples/selected-job-aggregate/capture.py --plan /path/to/collection.json --source-root /path/to/project --output /path/to/selected-jobs.json
python examples/selected-job-aggregate/review.py --manifest /path/to/selected-jobs.json --source-root /path/to/project
```

Capture records only bytes selected **at this local collection step**, not
claims that the producer actually used those settings or source files. A
digest created later from an unknown historical report does not establish
its original provenance. Keep the reviewed plan, settings and manifest
with the corresponding known local artifacts; do not silently recreate
the manifest when an expected job is missing or a report has changed.

Capture validates the selected coverage observation with the existing API.
It will not write a manifest for ordinary missing or incompatible selected
evidence. The output must be a new manifest path (the command never
overwrites an existing one), and report paths are made relative to the
manifest destination where possible. The manifest contains hashes and
paths, not source text or settings-file contents. Capture exit0 means a
local selection was recorded; exit2 means unavailable input. Preserve the
actual native test exits separately.
