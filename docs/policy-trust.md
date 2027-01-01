# Trusting the policy: `coverwhy-check` in CI

By default `coverwhy-check` reads `coverwhy.json` from the checkout. A pull
request can therefore lower its own thresholds, remove flags, reduce
`expected_reports`, add `ignore` rules or redirect `path_fixes`. Three opt-in
options prevent this. Their values must come from trusted CI metadata, never
from a file in the checkout.

| Option | Effect |
|---|---|
| `--policy-commit SHA` | Parse the `--config` path as committed at this trusted base commit. Reports and sources still come from the checkout. The checkout's copy is ignored (a note on stderr says when it differs). |
| `--expect-policy-sha256 HEX` | Refuse a policy with another SHA-256, with CRLF counted as LF. Works without Git. |
| `--expect-tested-commit SHA` | Refuse unless `HEAD` is this commit and tracked files are unmodified. Also becomes the report's commit. |

SHAs must be full 40/64-character commit IDs; refs and abbreviations are refused.
When Git trust bindings are used, the policy directory must use its real
checkout-relative path, not a linked worktree root or a linked directory
inside that checkout.

With `--policy-commit` or `--expect-tested-commit`, report files, `--baseline`
and `--diff` must not be committed at `HEAD` (directly or through a link), and
must not be inside a submodule. Files with multiple hardlinks are also refused because a tracked alias cannot be ruled out: evidence has to be produced by the run, not
shipped with the change. With any of the three options, `--baseline` also needs
`--git-base` or `--expect-baseline-commit`, so that an arbitrary old snapshot
is not accepted.

A binding that does not hold exits **2** and prints no verdict, **also with
`--advisory`**. Advisory mode forgives the result of a completed evaluation; a
wrong policy or commit means the requested evaluation did not happen. Exit 0/1
keep their meaning. With bindings, the JSON result gains a `trust` object
(`policy_sha256`, `policy_commit`, `tested_commit`). Without the options,
behavior and output are unchanged.

A legitimate policy change in a pull request is judged by the **old** policy
and takes effect after merge. Review it as you would a CI change. A new policy
file has to be merged before `--policy-commit` can use it.

## Threat model

The asset is the meaning of a passing coverage job: the reviewed policy was
applied to reports and sources for the commit CI meant to test.

**In scope** (an attacker who can change files in the pull request, but not the
workflow, its trusted values or the runner):

- relaxing or deleting the policy, or replacing it with a link;
- committing reports, snapshots or diffs, or linking report names to committed files;
- a checkout other than the intended commit (merge commit versus branch head),
  or tracked files modified after checkout;
- `git replace` objects, inherited `GIT_*` variables, hooks, `core.fsmonitor` and
  filter drivers changing what the policy check reads or executes. Git is run
  with hooks and fsmonitor off and the environment stripped; a configured filter
  driver is refused rather than run.

**Out of scope. These bypass the protection:**

- Anyone who can edit the workflow or its trusted values. On GitHub a
  `pull_request` run uses the workflow file **from the pull request's merge
  commit**, so this includes the pull request author unless something else stops
  it: required review of `.github/**` (CODEOWNERS plus branch protection), or a
  required workflow enforced from a repository ruleset. Do not switch to
  `pull_request_target` and run pull request code there.
- Code executed by the job. A test, build script or dependency can write a fake
  report that says every line ran, edit `.git`, or (in the same job) change
  `PATH` for later steps through `GITHUB_PATH`/`GITHUB_ENV`. Running the gate
  in a separate job protects the gate's tools, but **not** the truth of the
  reports, which the test job produced.
- A compromised runner, Git, Python or CoverWhy installation.

**A digest is an integrity check, not authentication.** Matching SHA-256 values
show that bytes are the expected bytes. They say nothing about who produced a
coverage report or whether a test ran. CoverWhy verifies no signature or
attestation.

## GitHub Actions example

`coverwhy.json` on the base branch lists `coverage-artifact/unit.info`, and
`.gitignore` should cover `coverage-artifact/`.

```yaml
name: coverage
on: pull_request
permissions:
  contents: read
jobs:
  test:
    runs-on: ubuntu-latest
    steps:
      # Pin every action to a full commit SHA in real use.
      - uses: actions/checkout@v4
        with: {persist-credentials: false}
      - uses: actions/setup-python@v5
        with: {python-version: "3.12"}
      - run: pip install -e . pytest pytest-cov
      - run: pytest --cov --cov-report=lcov:unit.info   # its exit status decides this job
      - uses: actions/upload-artifact@v4
        with: {name: coverage, path: unit.info, if-no-files-found: error}

  coverage-gate:          # make this job a required status check
    needs: test
    if: ${{ !cancelled() }}   # a skipped required check would count as success
    runs-on: ubuntu-latest
    steps:
      # Install BEFORE checkout, so no file of the pull request can be imported.
      - uses: actions/setup-python@v5
        with: {python-version: "3.12"}
      - run: |
          python -m venv "$RUNNER_TEMP/cw"
          "$RUNNER_TEMP/cw/bin/pip" install "git+https://github.com/OWNER/coverwhy@REVIEWED_FULL_SHA"
      - uses: actions/checkout@v4
        with: {fetch-depth: 0, persist-credentials: false}
      - uses: actions/download-artifact@v4
        with: {name: coverage, path: "${{ runner.temp }}/coverage"}
      - name: Check policy
        env:                  # pass values through env; never paste ${{ }} into the script
          TESTED: ${{ github.sha }}
          TEST_RESULT: ${{ needs.test.result }}
        run: |
          set -euo pipefail
          # The artifact is untrusted: copy only the named file into a directory
          # that must not exist yet (the change cannot pre-plant a link there).
          mkdir coverage-artifact
          cp -- "$RUNNER_TEMP/coverage/unit.info" coverage-artifact/unit.info
          # github.sha is GitHub's merge commit; its first parent is the base it merged into.
          base="$(git rev-parse --verify "${TESTED}^1")"
          status=0
          "$RUNNER_TEMP/cw/bin/coverwhy-check" --policy-commit "$base" \
            --expect-tested-commit "$TESTED" --git-base "$base" || status=$?
          # Coverage can never turn a failed test run into a pass.
          [ "$TEST_RESULT" = success ] || exit 1
          exit "$status"
```

Run the installed `coverwhy-check` script, not `python -m coverwhy_policy` from
the checkout: `-m` puts the current directory on the import path.

**Which commit?** By default `pull_request` checks out the merge commit
(`github.sha`), which is what the example tests and pins.
`github.event.pull_request.head.sha` is a different commit and will be refused
against a merge checkout. To test the branch head instead, check out `head.sha`
in **both** jobs, pin that value, and pass
`github.event.pull_request.base.sha` to `--policy-commit` and `--git-base`.
`base.sha` in the event can lag behind the base that the merge commit used, so
do not mix the two forms. The policy commit is chosen independently of the diff:
with a head checkout the diff and a baseline snapshot use the merge base, while
the policy should still come from the trusted base tip.

**Exit codes in one job.** If tests and the gate share a job, keep the test
status and still run the check (this gives the weaker isolation described above):

```bash
tests=0; pytest --cov --cov-report=lcov:unit.info || tests=$?
gate=0;  coverwhy-check ... || gate=$?
if [ "$tests" -ne 0 ]; then exit "$tests"; fi
exit "$gate"
```

**Digest lock instead of, or with, the base commit.** Keep the digest in a
repository variable that pull requests cannot set, pass it through `env:` and
use `--expect-policy-sha256 "$POLICY_SHA256"`. Compute it from the reviewed
branch with `git show main:coverwhy.json | sed 's/\r$//' | sha256sum`. A policy
change then needs the variable updated too.

## Limitations

- Reports are not bound to a commit. An old or fabricated **untracked** report
  is accepted if it is consistent with the sources. Use a fresh checkout and
  generate reports in the same workflow run.
- `--expect-policy-sha256` alone uses no Git: it checks neither the tested
  commit, the worktree, nor whether reports were committed.
- Untracked files do not make the worktree dirty, and changes inside a
  submodule's worktree are not checked.
- The policy is only part of what decides coverage. The pull request still
  controls coverage tool settings (`.coveragerc`, exclusion pragmas such as
  `# pragma: no cover` or `LCOV_EXCL_*`), build tags, test selection, and can
  move code into a path the trusted policy already ignores. Review those.
- A baseline snapshot is bound to its declared commit label only. Take it from
  a trusted base-branch run's artifact; its contents are not authenticated.
- Partial (blobless) clones are refused, and a shallow clone must contain the
  named commits. Git's global configuration is not read, so a `safe.directory`
  exception set there does not apply (relevant to some container jobs); the
  check then fails closed.
- Git is found through `PATH`.
