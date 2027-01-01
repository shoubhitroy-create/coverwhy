# Codecov and CoverWhy: capability matrix for the aggregate service

**This is a documentation comparison. Codecov was not executed, no account was
used, and its source code was not inspected.** The Codecov column says what its
documentation says, which may differ from what the product does. There are no
scores, totals or overall verdicts here.

## How to read it

- Codecov pages were read on 2026-12-30. Links are in the table; page dates and
  reading limits are listed under [Sources](#sources).
- **CoverWhy 0.8.0** is the published package. It was described from the public
  checkout `9737295f`, two commits after the `v0.8.0` tag.
- The W7 column was written before W10. W10 adds source-only previews that it does
  not describe, among them local test analytics, a history exchange, a static team
  dashboard and offline GitHub check and comment payloads. Read their own documents.
- **W7** is a private, unpublished candidate. It still carries version 0.8.0 but
  is not that release. Entries come from its source, CLI help and documentation.
- **Aggregate service** is new, experimental and source-only. Its column says what
  it is built to do; the Verification column says what local tests exercised, on
  Linux only. Passing tests are not evidence of production use.
- "Asserted" means supplied by the caller and not checked against Git or CI.

## Matrix

| Capability | Codecov, per its documentation (read 2026-12-30) | CoverWhy 0.8.0 (published) | W7 (private candidate) | Aggregate service (experimental) | Verification | Unsupported or gap in CoverWhy |
|---|---|---|---|---|---|---|
| Status checks | Posts `project`, `patch` and `changes` commit statuses with `target`, `threshold`, `informational` and per-flag or per-path scopes. [Status checks](https://docs.codecov.com/docs/commit-status) | Gates act through the CI job's exit code: `--min-coverage`, `--max-drop-pp`, `--min-changed-coverage`. Posts nothing to a forge. | `coverwhy-check` adds project, patch, flag, component and unchanged-line gates in one run. `coverwhy_pr_check_preview` prints a local JSON plan and sends nothing. | a derived `gate` per stored run. Only `passed` is a pass; native failure, missing policy, advisory mode, inconclusive evidence, test failures beside a claimed native success and partial shards each prevent it. Not a CI status. | Tested: every gate value, filter agreement, `--require-gate` exit codes (`test_service_contract`, `_store`, `_cli`) | No commit status is posted by any CoverWhy version. |
| Pull request comments | Comments with configurable layout, update behaviour and posting conditions. [Pull request comments](https://docs.codecov.com/docs/pull-request-comments) | The Action writes to the job summary. No comment. | Same boundary. | None. | Nothing to verify | No PR comments. |
| Line annotations and overlays | GitHub Checks patch annotations, which the page says will be deprecated; it recommends the browser extension. [GitHub checks](https://docs.codecov.com/docs/github-checks), [browser extension](https://docs.codecov.com/docs/the-codecov-browser-extension), [VS Code extension](https://docs.codecov.com/docs/vscode-extension), [source view](https://docs.codecov.com/docs/viewing-source-code) | Offline projection of saved evidence to workflow annotation lines; HTML reports. | Same, plus further local previews. | None. It stores no source, paths or line data. | Nothing to verify | No hosted source view with coverage. |
| Flags | Labels given at upload; per-flag statuses, comments and historical charts. The page warns that several flags on one report give each flag the whole report's coverage. [Flags](https://docs.codecov.com/docs/flags) | No flag concept; compare separate report files. | Flags in `coverwhy.json` bind a name to a format and report list, with per-flag gates. `coverwhy-history` can record named suites. | `flag:NAME` scopes with observed, incomplete, missing or carried state. | Tested: six native ecosystems through ingest and query (`test_service_native_fixtures`) | Flag gates and history are not in the published package. |
| Components | Path or flag filters defined in `codecov.yml`, not at upload; statuses, comments and coverage over time. The page says flags have more UI support. [Components](https://docs.codecov.com/docs/components) | No named components; `--by-package`, `--exclude` and diff filters. | Path-based components with their own gates. | `component:NAME` scopes stored as given in the policy result. | Tested with native fixtures, as for flags | A new component cannot be back-filled from old runs, because no line data is kept. |
| Carryforward | With `carryforward: true`, a flag with no upload takes its coverage from an earlier commit. The UI marks it and names the source commit; carried flags are hidden from comments by default. [Carryforward flags](https://docs.codecov.com/docs/carryforward-flags) | None. | Shown as stale history, never counted in current scores or gates; bounded by `max_carried_runs`. | state `carried` with the source commit and no counts. | Tested: a carried flag from a real policy run has no counts and names its commit | Deliberately different: carried coverage does not contribute to a current total. Partial-run monorepos lose that convenience. |
| Commit and branch history, trends | Hosted commit, branch and pull data; a coverage trend API with 1, 7 and 30 day intervals and branch and date filters. [Coverage trend API](https://docs.codecov.com/reference/repos_coverage_list), [flag trends](https://docs.codecov.com/docs/flags) | Two-report comparison; an ordered-receipt timeline preview. No store. | `coverwhy-history`: local SQLite, aggregate counts per project, branch and scope, trend JSON and an offline page. Identity is asserted. | runs keyed by project, repository, branch, commit and run ID; paged history per scope, ordered by asserted time. | Tested: out-of-order arrival, gaps, unit changes, equal times, paging. Linux only | No Git ancestry lookup, no automatic collection, no per-file history. |
| Choosing the comparison base | Picks a parent with passing CI by default. If the PR base has no report it can adjust an earlier one ("pseudo-comparison"). [Comparing commits](https://docs.codecov.com/docs/comparing-commits) | The caller supplies the baseline; `coverwhy-baseline` handles saved bundles. | `--git-base` binds a snapshot to the real merge base and rejects a mismatch. | records the policy's `baseline_commit`; selects nothing. | Tested as a stored field only | No automatic base selection or substitute base. |
| Several repositories, organization view | Compare coverage across an organization's repositories by date range. [Organization analytics](https://docs.codecov.com/docs/organization-analytics) | None. | One history database can hold several projects; no cross-project view. | lists projects and filters runs by repository. Projects and repositories are never merged. | Tested: identical run IDs in separate projects and repositories stay separate | No organization dashboard or roll-up. |
| Test analytics | JUnit XML only. Run times, failure rates, failed tests and tests known to be flaky, in the UI and PR comments; results kept 60 days. Flaky detection depends on plan for private repositories. [Test Analytics](https://docs.codecov.com/docs/test-analytics), [product page](https://about.codecov.io/product/feature/test-analytics/) | `coverwhy-tests` explains one run, compares two, and lists per-test outcomes over supplied files. It never labels a test flaky. | Same, with stricter identity handling; `coverwhy-history` keeps test totals only. | test totals per run, with an incomplete state. No test names, durations or messages. | Tested: totals for Python, JS, Java and .NET JUnit. Go fixture has no JUnit; CTest JUnit is refused | No flaky detection, failure rates or slow-test trends from the store. |
| Uploads and merging | CI uploads by CLI or action. Uploads for a commit are merged automatically, also across languages, and never overridden. [Merging reports](https://docs.codecov.com/docs/merging-reports), [CLI upload](https://docs.codecov.com/docs/codecov-uploader) | `coverwhy-merge-lines` merges 2 to 32 compatible coverage.py, LCOV or Cobertura reports, with the caller attesting same revision and configuration. | Policy flags merge shards and check `expected_reports`. Missing or conflicting shards are inconclusive. | no upload endpoint. A local command ingests one evidence file per run; shard state is asserted and stored. An identical repeat is a duplicate; a different one is a recorded conflict. | Tested: duplicate, conflict, concurrent writers, writer killed mid-write and mid-commit | No network upload and no server-side merging of raw reports. |
| Late or partial evidence | Notifications wait for CI, and `after_n_builds` waits for a set number of uploads. [Notifications](https://docs.codecov.com/docs/notifications) | Compares what it is given; missing scope is reported. | `inconclusive` fails the gate. | partial shards forbid observed counts and cannot be `passed`. Late shards are not joined to a stored run. | Tested: partial and missing shards never give `passed` | No waiting or later completion of a run. |
| Report formats | A long list including Cobertura, JaCoCo, Clover, LCOV, gcov and Go. [Supported formats](https://docs.codecov.com/docs/supported-report-formats) | Go, coverage.py JSON, LCOV, Cobertura; JaCoCo and Clover for changed lines only. | Policy accepts Go, coverage.py, LCOV, Cobertura and JaCoCo; a separate gcov preview. | reads a CoverWhy policy result and JUnit XML, not raw coverage. | Tested with native coverage.py, LCOV, Cobertura, JaCoCo and Go reports | Fewer formats. |
| Self-hosting | A Docker Compose repository, described as a quick proof of concept, not security-hardened, with Helm or Terraform recommended for production. Includes a 50-seat licence and a script to make larger ones. Statements about availability conflict; see [below](#self-hosting-statements-that-conflict). [Repository](https://github.com/codecov/self-hosted), [install guide](https://docs.codecov.com/docs/installing-codecov-self-hosted) | No server; runs locally. | No server. | Python standard library and one local SQLite file, with a read-only HTTP view on 127.0.0.1. | Tested on one Linux machine. No Windows, macOS, container or long-running trial | Not comparable in scope: one machine, no multi-user deployment, no high availability. |
| Sign-in and team access | Sign-in through GitHub, GitLab or Bitbucket, provider admins carried over, seats for private repositories, optional Okta. [Self-hosted OAuth](https://docs.codecov.com/docs/set-up-oauth-login), [administration](https://docs.codecov.com/docs/administration), [Okta](https://docs.codecov.com/docs/securing-access-to-codecov-ui-with-okta) | None; file permissions only. | None. | **no authentication**. Loopback only, so other local users may be able to read it. | Tested: loopback bind only; refused on another address; foreign Host and Origin refused | No accounts, roles or per-repository access. Do not expose it through a proxy. |
| Upload authentication | Repository and organization tokens. Tokenless uploads in stated public-repository cases. [Tokens](https://docs.codecov.com/docs/codecov-tokens) | Not applicable. | Not applicable. Policy digests and commit bindings check integrity, not origin. | whoever can write the database file can ingest. Digests show equal bytes, not who ran the tests. | Not a feature; nothing to verify | No producer authentication. |
| Notifications | Slack app and Gitter, with thresholds and branch, flag and path filters. [Notifications](https://docs.codecov.com/docs/notifications), [Slack](https://docs.codecov.com/docs/slack-integration) | None. | None. | None. | Nothing to verify | No notifications. |
| API | Authenticated REST API for commits, comparisons, flags, components, trends and test results. [API overview](https://docs.codecov.com/reference/overview) | Versioned JSON output from commands. | Same, plus history JSON. | GET and HEAD for projects, runs, run, history, conflicts and tests, with bodies identical to CLI output. | Tested over real sockets: bodies equal CLI bytes; other methods refused | No comparison, file, flag-list or component-list endpoint. |
| Bundle analysis, badges, graphs | JavaScript bundle analysis, status badges and embeddable graphs. [Bundle analysis](https://docs.codecov.com/docs/javascript-bundle-analysis), [badges](https://docs.codecov.com/docs/status-badges), [graphs](https://docs.codecov.com/docs/graphs) | No JavaScript bundle explorer, badges or graphs; a saved binary-size comparison preview. | A local history page. | None. | Nothing to verify | No equivalent. |
| Moving from Codecov | Not applicable. | None. | `coverwhy-migrate` translates a subset of `codecov.yml` offline and lists what it cannot translate. | does not read `codecov.yml` or import Codecov history. | Nothing to verify | No import of past Codecov data. |

## Where Codecov still has the advantage

According to its documentation, Codecov offers these and CoverWhy does not:

- Results appear in the pull request as statuses and comments, with no custom
  plumbing between the tool and the forge.
- CI jobs on different machines upload to one place, and reports are merged
  there. The aggregate service needs evidence brought to one computer.
- Teams get sign-in, roles inherited from the Git host, and private-repository
  access control. The service has none and must stay on one trusted machine.
- Hosted history needs no database to run, back up or repair, and can be browsed
  down to files and lines.
- Flaky-test detection, failure rates and run times across branches.
- Automatic choice of a comparison base, including when the real base has no
  report.
- Carryforward that produces a usable total when only some suites run.
- More report formats, Slack notifications, editor and browser extensions,
  bundle analysis, badges and a wider API.
- An established product with paid support plans. The aggregate service is new,
  experimental and has no users to learn from yet.

A team that depends on any of these should keep Codecov. The two can run side by
side.

## Self-hosting statements that conflict

Codecov's pages do not agree, and this comparison does not settle it:

- The [general FAQ](https://docs.codecov.com/docs/frequently-asked-questions)
  (updated 2026-11-25) says Codecov does not offer on-premise Codecov and sends
  existing self-hosted customers to the install guide.
- The [self-hosted FAQ](https://docs.codecov.com/docs/frequently-asked-questions-1)
  says it is free and invites readers to clone the repository.
- The [install guide](https://docs.codecov.com/docs/installing-codecov-self-hosted)
  says a licence is only a technical requirement and never has to be bought. The
  [Docker Compose page](https://docs.codecov.com/docs/deploying-with-docker) says
  a trial key from sales is needed.

## Sources

Read on 2026-12-30 as the published Markdown of each linked `docs.codecov.com`
page. Many of these pages were last updated on 2025-11-11. Later update dates seen: Test
Analytics 2026-01-06, CLI upload 2026-06-07, YAML reference 2026-07-23, FAQ
2026-11-25.

Reading limits:

- **Self-hosted README:** the raw file could not be fetched. The rendered
  repository page was read through a tool that extracts and summarizes text.
  The licence statements were also checked in the install guide.
- **[Pricing page](https://about.codecov.io/pricing/):** fetched, but the
  per-plan tick marks did not survive text extraction. No plan-by-plan claims
  are made from it. Plan limits here come from the product page, and the FAQ
  adds that the `team` plan has patch coverage only.
- **Not found (404):** `docs/installing-codecov`, `docs/viewing-commits` and
  `docs/teams-and-users`. Nothing is claimed from them.
- Images and videos in the documentation were not reviewed.
