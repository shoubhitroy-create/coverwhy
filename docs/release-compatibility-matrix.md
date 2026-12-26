# Audit release compatibility across platform/runtime cells (experimental)

A release needs distinct evidence for native OS/architecture, runtime/tool
versions, tests, packaging, clean installation and relevant native report
producers. A cancelled macOS runner does not establish either a native pass or
a code failure. A green label named “macOS arm64” is not proof that the
required test ran on native Apple silicon.

This offline matrix tool compares declared requirements against explicit
saved observations for an exact release candidate. It does not run checks,
probe the machine, access CI or package repositories, retry CI jobs, merge,
publish or make an automatic release decision.

From the source checkout:

```sh
python coverwhy_compatibility_matrix.py examples/compatibility-matrix/contract.json examples/compatibility-matrix/after.json
python coverwhy_compatibility_matrix.py examples/compatibility-matrix/contract.json examples/compatibility-matrix/after.json --before examples/compatibility-matrix/before.json
python coverwhy_compatibility_matrix.py examples/compatibility-matrix/contract.json examples/compatibility-matrix/after.json --before examples/compatibility-matrix/before.json --local-identifiers --json
```

The supplied files are **minimized synthetic fixtures**, not actual native Mac
checks or the project's hosted release results. They model the practical
problem of separately maintaining Linux, Windows, Intel macOS and Apple
silicon macOS evidence. The baseline has an exact recorded native Linux
packaging result, an Intel macOS test result, and a Windows test failure.
The later candidate records a native Linux packaging failure before producing
an artifact, a recovered Windows test, no new Linux installation result, a
cancelled Intel macOS provider job, an arm64-named provider success without
an actual runtime probe, and an explicitly reported unavailable native
producer runner. These remain distinct. The Intel result becoming unverified
does not count as a native failure, nor does the arm64 label count as a pass.

## Expected matrix contract

Create an explicit JSON contract for the cells and required checks that you
want to verify.

```json
{
  "version": 1,
  "matrix_id": "example-release-matrix",
  "cells": [
    {
      "cell_id": "mac-arm-py312",
      "axes": {
        "os": "macos",
        "architecture": "arm64",
        "runtime": {"name": "python", "version": "3.12.16"},
        "tools": {"go": "1.23.12"}
      },
      "checks": [
        {"check_id": "unit", "kind": "test", "native_required": true},
        {"check_id": "clean-install", "kind": "install", "native_required": true},
        {"check_id": "native-report", "kind": "producer", "native_required": true}
      ]
    }
  ]
}
```

Supported fixed operating system axes: linux, windows, macos, freebsd.
Architectures: x86_64, arm64, x86, armv7, riscv64, ppc64le, s390x. These
are labels you must accurately record from the actual execution environment,
not inferred from a CI job name. Runtime name/version and required tool
versions use exact literal identities. A requirement for Python 3.12 is not
automatically satisfied by a record saying 3.12.16; specify exactly the
version evidence your process intends to compare. Expected tool versions
must be observed exactly; additional observed but unrequired tools are
reported separately, not silently treated as a mismatch. Missing or unknown
observed runtime/tool versions are `null` (or absent from the observed tool
map), never a guessed string. Identical full axis cells and duplicate check
identities are rejected.

Each declared check is required. Kinds are `test`, `packaging`, `install`,
`producer`, `smoke`, `other`. A test result does not satisfy installation
or packaging, and an Intel macOS result does not satisfy arm64. Explicit
`native_required: false` may permit a non-native execution result on the
declared observed axes, but it never becomes a native pass. Optional
`artifact_required` defaults true for packaging and installation. Explicitly
set it false only for a check whose contract does not concern a built artifact.

## Saved result file and candidate identity

Capture observations in a separate JSON file per release candidate. Example:

```json
{
  "version": 1,
  "matrix_id": "example-release-matrix",
  "records_complete": true,
  "candidate": {
    "commit": "aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa",
    "tree": "bbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbb",
    "artifacts": [
      {
        "cell_id": "mac-arm-py312",
        "check_id": "clean-install",
        "build_id": "cccccccccccccccccccccccccccccccccccccccccccccccccccccccccccccccc"
      }
    ]
  },
  "records": [
    {
      "cell_id": "mac-arm-py312",
      "check_id": "clean-install",
      "status": "passed",
      "commit": "aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa",
      "tree": "bbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbb",
      "build_id": "cccccccccccccccccccccccccccccccccccccccccccccccccccccccccccccccc",
      "observed": {
        "axes": {
          "os": "macos",
          "architecture": "arm64",
          "runtime": {"name": "python", "version": "3.12.16"},
          "tools": {"go": "1.23.12"}
        },
        "execution": "native",
        "source": "runtime_probe"
      }
    }
  ]
}
```

Use full lowercase Git object IDs, 40 or 64 hex characters, not short SHA or
branch names. The candidate commit is required; tree is optional, but if
both supplied trees conflict for the same commit, the record is not accepted.
Omitted record commit means unverified candidate association. For any
declared artifact requirement, supply an expected SHA-256 digest in the
candidate's exact cell/check artifact mapping and the digest of the actual
artifact observed/tested in the record. Installer and packaging artefact
declarations are separate even when they refer to the same wheel hash.
A missing/conflicting digest is not a candidate artifact pass. An explicit
`artifact_produced: false` on a failed packaging attempt allows a recorded
native packaging failure *before* an artifact exists, when the rest of the
candidate and runtime evidence agrees. Absence of the artifact digest alone
does not establish that no artifact was produced. If true, supply the exact
digest.

Statuses: passed, failed, queued, running, cancelled, runner_unavailable,
skipped, not_run, timed_out, neutral, unknown. A normalized result is from a
saved check-specific outcome, not guessed from an execution script or job
label. Explicit runner-unavailable is a recorded circumstance, not inferred
from a cancellation. Capturing a runtime probe on a cancelled job does not
prove that the required check completed. Missing expected cell/check results
remain gaps, even if the caller declares the selected list complete.

`observed.source: runtime_probe` denotes actual caller-supplied captured
runtime axes and execution mode (`native`, `emulated`, `cross_compile`,
`unknown`). It is not independently authenticated by this tool. A caller
statement without recorded probe evidence uses `source: caller_attested`
and remains separate from native pass/failure evidence. Set `observed: null`
or omit it when unavailable. For cross-compilation, actual execution axes
describe the host where the check ran, not a guessed target machine. A
non-native pass cannot satisfy a native-required check. Native pass/failure
classification requires compatible exact revision, applicable artifact
identity, expected captured dimensions and native execution evidence.
Different commit evidence is not accepted automatically even if its tree
looks equal.

For explicit identical-tree reuse, the original record and candidate must
supply the same exact tree, and the record must contain:

```json
{
  "identical_tree_attestation": {
    "from_commit": "aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa",
    "to_commit": "dddddddddddddddddddddddddddddddddddddddd",
    "tree": "bbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbb"
  }
}
```

All three identities must match the actual supplied record/candidate,
and source/destination commits must differ. This is separately reported as
attested tree-reuse evidence, **not fresh native verification of the new
commit**, and does not waive artifact mismatch or required platform evidence.
The checklist still calls for fresh exact-candidate verification.

## Explicitly map saved GitHub Actions job metadata

A result file may additionally contain an optional `github` object:

```json
{
  "github": {
    "jobs": {
      "total_count": 1,
      "jobs": [
        {
          "id": 123,
          "run_id": 456,
          "run_attempt": 1,
          "head_sha": "aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa",
          "name": "macOS (arm64) unit job",
          "status": "completed",
          "conclusion": "cancelled",
          "started_at": null,
          "completed_at": null,
          "steps": []
        }
      ]
    },
    "mapping": [
      {
        "name": "macOS (arm64) unit job",
        "cell_id": "mac-arm-py312",
        "check_id": "unit"
      }
    ]
  }
}
```

The minimized example follows the public
[GitHub Actions Jobs API schema](https://docs.github.com/en/rest/actions/workflow-jobs).
The adapter uses the existing strict saved Jobs API reader, never API
requests. Supply one saved run/attempt's Jobs API object and explicitly
declare exact, unique job name -> required cell/check mapping. Missing or
ambiguous names remain separate gaps; no fuzzy matching, no automatic
mapping from labels or runner names, no last-result-wins selection of
duplicate attempts. A mapped provider result and a custom observation for
the same required check cannot be silently combined; explicitly select
one record. Provider status never supplies actual runtime axes or artifact
identity. A green named job is **provider status only**, not a native test
pass. Cancellation is not automatically runner unavailability. Missing
pages, unverified scope, unknown provider status, unmapped jobs and ambiguous
mapping counts remain visible. This adapter does not infer that multiple
required checks executed from one job's success.

## Comparing candidates and using the checklist

The same explicit contract applies to both selected result files. Count
recorded native pass-to-failure and failure-to-pass separately from newly
unverified results. A previously recorded Mac native pass followed by a
cancelled or missing candidate job is evidence deterioration, not a proven
native regression. Exact candidate failure-to-pass is a saved-result transition,
not proof of causal repair or guarantee of release quality. Newly observed
other architectures do not fill old missing cells. Provider-only or
identical-tree-attested evidence is not promoted to fresh native pass.

The text report shows a small platform table and prioritized required
check gaps, by kind and fixed platform/architecture; full positional
records and checklist are in `--json`. Use `--local-identifiers --json`
for an explicit private checklist including exact cell/check names,
expected runtime/tool versions, commit/tree/build identities and observed
fields. Follow the suggested verification actions yourself or with an
authorized CI workflow; the analyzer never retries jobs or releases anything.

## Privacy, limits and validation

Default output contains ordinal cells/checks, fixed OS/architecture and
kind labels, counts and evidence classifications; exact identifiers,
versions and revision/artifact hashes are omitted until explicit
`--local-identifiers`. Provider URLs, runner names/labels, credentials
and log text are never emitted. Even counts and platform labels may reveal
internal activity; review before sharing.

Each JSON input is bounded by the existing 8 MiB strict saved JSON loader,
including duplicate-key and nonfinite-number rejection. Up to 128 distinct
expected cells, 32 checks per cell, 2,048 total required checks, 4,096 selected
result/mapping records, 32 tool versions per axes and 256 UTF-8 bytes per
identifier/version. GitHub input uses the existing bounded Jobs API
shape/row/step/parser checks. Unknown versions, invalid shapes or conflicting
explicit attestations abort; one redirected JSON input may be used.
No runtime network, commands, filesystem discovery or input mutation.
Exit 0 means an advisory report was produced, even with failures or missing
evidence; invalid input and ordinary output failures return 2.

Tests use minimized constructed saved records, the official provider shape,
randomized required-check reconciliation and exact artifact/commit/architecture
counterexamples. They exercise the CLI and privacy in the local Python
environment, not actual cross-platform CI execution. No native macOS or
Windows result is claimed from this analyzer's local tests.
