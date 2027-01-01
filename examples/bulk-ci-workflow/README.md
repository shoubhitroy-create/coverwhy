# Provider-Independent Bulk CI Workflow Fixture

This directory contains a self-contained, offline synthetic multi-package
monorepo fixture plus five CI provider configs that all invoke the exact same
provider-independent orchestrator: [`scripts/coverwhy_ci_workflow.py`](../../scripts/coverwhy_ci_workflow.py).

## Status & Honest Limitations

- All 5 provider configs under `providers/` are **`static_syntax_validated` / `hosted_unverified`**
  (never executed on hosted GitHub Actions, GitLab CI, CircleCI, Azure Pipelines,
  or Jenkins runners).
- `run.ps1` is **`static_syntax_only` / `pwsh_unverified_on_linux_host`** (`pwsh` is not installed on this host).
- `java-tax` and `dotnet-vat` are included for multi-language layout discovery
  and honestly report `unavailable` offline when local JaCoCo/NuGet caches are
  absent.
- `native-calc` emits GCC plain `.gcov` text parsed by `coverwhy_gcov.parse_gcov`. Explicit native v2 `gcov -j` artifacts (`.gcov.json.gz`) are discovered and parsed as well.
  On GCC 13, `gcov -j` emits `format_version: "1"` JSON, whereas
  `coverwhy_gcov.parse_gcov_json_lines` requires `format_version: "2"`. The
  workflow surfaces that honestly rather than treating v1 as v2.
- No remote PR publisher is added here. Receipt stage 5 links the existing
  local PR review contract in [`examples/local-pr-review/README.md`](../local-pr-review/README.md).
- No credentials, network access, or third-party Python packages are required.

## Quick Run (POSIX)

```sh
sh examples/bulk-ci-workflow/run.sh /tmp/cw-work /tmp/cw-out /tmp/cw-cache
```

## Files

- `workflow-config.json`: declarative CoverWhy workflow config (explicit expected jobs & units).
- `coverwhy.json`: real `coverwhy_policy.py` config (separate per-language gates, no mixed-unit total).
- `run.sh`: minimal POSIX runner executing Python (stdlib `trace` -> LCOV), Go (`go test -coverprofile`), Node.js (`node --test --experimental-test-coverage --test-reporter=lcov`), and GCC/gcov.
- `run.ps1`: static-only PowerShell wrapper.
- `providers/`:
  - `github-actions.yml` (`contents: read`, pinned SHAs, `if: always()`)
  - `gitlab-ci.yml` (`when: always`, `needs`, preserved `NATIVE_EXIT`)
  - `circleci.yml` (no `when: always` on `store_artifacts`; `persist_to_workspace` + `workflows.requires`)
  - `azure-pipelines.yml` (`condition: succeededOrFailed()`)
  - `Jenkinsfile` (`post { always { ... } }`, explicit `NATIVE_EXIT`)
- `monorepo/`: synthetic packages for Python, Go, JavaScript, C/C++, Java, and .NET.

## Interpreting Stage 3 counts

Coverage counts are per selected job. Two reports with matching line units
(or the same format) can overlap and must not be summed as if disjoint.
A unit bucket emits a numeric score only when exactly one selected job of
that unit has a complete parsed report. Multiple selected jobs of one unit
have `multiple_jobs_without_source_union` with null aggregate counts and
percent, while individual job counts remain visible. Mixed units are not
blended. To evaluate source unions with explicit identities, select the
separate validated selected-job aggregate manifest; its result is reported
separately. None of these advisory per-job counts replaces the native policy
gate.
