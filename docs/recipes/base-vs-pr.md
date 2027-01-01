# Show Go coverage on a pull request without enforcing a target

A reviewer should be able to open the **Actions run → Summary** and see what changed, even on a fork PR to a new repository. This recipe needs no coverage-service account, upload token, or PR comment. A lower percentage or a change in the files measured is information, not a failing check. A broken test or an unreadable report still fails the job.

## Try the report before adding CI

From a checkout of CoverWhy:

```bash
python3 coverwhy.py examples/base.out examples/head.out --by-package
```

The sample goes from **8/20 (40%) to 8/10 (80%)**. No additional statements were covered. The package `app/db` appears only in the baseline, accounting for the entire **+40 percentage points**. A reviewer would first check whether its ten uncovered statements were deleted or just left out of the test run.

## One module: copy this workflow

Save as `.github/workflows/coverage-diff.yml` in the repository being tested. This compares the **base tip and the actual PR head** named by the event, not GitHub’s synthetic test-merge commit. If the PR is behind the base, the comparison can include changes from the base branch, too.

```yaml
name: Coverage diff
on: pull_request
permissions:
  contents: read
jobs:
  compare:
    runs-on: ubuntu-latest
    timeout-minutes: 20
    steps:
      - uses: actions/checkout@11bd71901bbe5b1630ceea73d27597364c9af683 # v4.2.2
        with:
          ref: ${{ github.event.pull_request.base.sha }}
          path: baseline
          persist-credentials: false
      - uses: actions/checkout@11bd71901bbe5b1630ceea73d27597364c9af683 # v4.2.2
        with:
          repository: ${{ github.event.pull_request.head.repo.full_name }}
          ref: ${{ github.event.pull_request.head.sha }}
          path: candidate
          persist-credentials: false
      - uses: actions/setup-go@d35c59abb061a4a6fb18e82ac0862c26744d6ab5 # v5.5.0
        with:
          go-version-file: candidate/go.mod
          cache: false
      - name: Measure base
        working-directory: baseline
        run: go test -coverprofile=../base.out ./...
      - name: Measure PR
        working-directory: candidate
        run: go test -coverprofile=../head.out ./...
      - name: Explain the difference in the run summary
        uses: shoubhitroy-create/coverwhy@7c06e37141d3890e4bc4a6b336314a750ff4a35e # v0.8.0
        with:
          base: base.out
          head: head.out
          by-package: 'true'
```

If your project already produces a profile, keep its existing test command **on both revisions**, including identical tags, package filters, and test scope. For example, if `make test-with-coverage` emits `c.out`, run the target in each checkout and point the last step at `baseline/c.out` and `candidate/c.out`. Don’t compare an integration profile on one side with a unit-test profile on the other. Use a Go version compatible with both revisions.

Keep `pull_request`, a GitHub-hosted runner and read-only permissions. PR tests run contributor code: don’t add secrets, write access, or switch to `pull_request_target` to make a comment. The action writes a run summary instead. When updating an action, review the new revision and replace the full SHA.

## Multiple modules, including nested ones

A root `go test ./...` does not test packages inside a nested module. Collect each revision separately as in the [multi-module example](../../examples/multi-module.yml). Put each profile at the same **module-relative path** on both sides (e.g. `reports/base/services/api/cover.out` and `reports/head/services/api/cover.out`); don’t silently omit modules that have been added or removed. Use names that match the modules you actually ship; tool and fixture modules may not belong in your test scope.

The composite action above accepts profile **files**, not directories. For multiple modules use the CLI; omit thresholds and `--strict-scope` while starting advisory (`examples/multi-module.yml` opts into `--strict-scope` to flag added/removed modules):

```bash
coverwhy reports/base reports/head --by-package --html coverage.html
```

Open the HTML for matched module comparisons and a list of unmatched profiles. A head-only profile means **no comparable baseline**, not “the module improved from 0%.” If adapting the multi-module example for an organization requiring immutable dependencies, also pin its checkout, setup, artifact-upload and CoverWhy install references. For CLI installation of the v0.8.0 release in a virtual environment:

```bash
python3 -m pip install coverwhy==0.8.0
# Or the v0.8.0 release archive:
# python3 -m pip install 'https://github.com/shoubhitroy-create/coverwhy/archive/refs/tags/v0.8.0.zip'
```

Suggested project README or workflows README text: “Open the PR’s **Coverage diff** Actions run and read its **Summary**. Reporting uses local Go profiles and needs no service token. To adopt a hosted coverage service later, keep the profile-generation steps and configure that service separately.”

Have `covmeta.*` and `covcounters.*` rather than `-coverprofile` text?
[Compare two Go integration-run directories locally](go-integration-counters.md).
