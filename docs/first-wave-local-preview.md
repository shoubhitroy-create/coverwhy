# Experimental additional local diagnostics

This historical development inventory describes experimental diagnostics now included in v0.8.0. It is not an assertion of stable interfaces, native producer support or independent adoption. Existing
coverage, strict JUnit, baseline and platform semantics remain unchanged.
Six fixed family routes delegate the explicit arguments to reviewed local
specialist packages. The five 100-selector families and ten supply
family commands provide **510 executable diagnostic selectors**; the supply
family also has 100 reviewed diagnostic reason codes. This is an
implementation inventory, not 510, 600 or any other number of distinct
user problems: cross-family overlap, grouped reason codes and producer
limitations must be evaluated separately.

## Source or installed local candidate

Use `coverwhy-platform catalog --json` or, in a source checkout,
`python -m coverwhy_platform catalog --json`. The six families:

| Family route | Explicit input | Example source command |
|---|---|---|
| operations-preview | One versioned normalized saved receipt | `python -m coverwhy_platform operations-preview rollout-convergence examples/ops-preview/rollout-convergence.review.json` |
| supply-review | Saved dependency/build/distribution/provenance metadata | `python -m coverwhy_platform supply-review constraints examples/supply-diagnostics/constraints.json --json` |
| test-ops | One normalized test operation receipt | `python -m coverwhy_platform test-ops acceptance-criteria examples/test-operations/acceptance-criteria.json --json` |
| runtime-diagnostics | One normalized recorded system/runtime receipt | `python -m coverwhy_platform runtime-diagnostics cgroup-cpu-throttling examples/runtime-diagnostics/cgroup-cpu-throttling.json` |
| source-review | Two explicitly selected source, patch or saved Git metadata inputs | `python -m coverwhy_platform source-review parameter-contract examples/source-review/api-before.py examples/source-review/api-after.py --same-scope --json` |
| interop-diagnostics | One versioned normalized interoperability receipt | `python -m coverwhy_platform interop-diagnostics avro-reader examples/interop-diagnostics/batch1/avro-reader-finding.json` |

Run the chosen family `--help` to see supported selectors. The operations
and runtime families also expose `catalog`. Detailed evidence contracts are
provided with each family in this source checkout. The examples are
primarily controlled synthetic normalized receipts, with some source or
native producer demonstrations; they do not establish real deployment,
third-party adoption, live state or universal parser compatibility.

## Privacy and package boundary

All six use the common anchored explicit-file and output helper. Select
ordinary, unlinked local files in non-private directories; no source
execution, automatic collection, network, package installation, change,
release or default gate occurs. Reports may still carry sensitive
numeric observations; review before sharing. No general PR-health,
workbench or editor adapter for these new schemas is implied.
The local wheel uses an exact independent manifest of reviewed code and a
small set of static nonexecuting normalized JSON examples. Source review
Python example files, negative fixtures and test producers stay in the
source checkout; they are not runnable Python sample assets in the wheel.
Installed smoke tests copy only fixed reviewed fixture bytes into fresh
single-link regular files before using strict read boundaries. This
does not authorize copying or reading user-selected hardlinks or
private paths. Native Windows, macOS and real producer/GUI evidence
remain separate acceptance steps; these previews do not change the live
product pins or release policy.
