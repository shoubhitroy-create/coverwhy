# Adoption & Evidence Tracker

> **Strict accounting rules:** Local tests are **never** counted as external users. Unanswered outreach is **never** counted as adoption. Downloads and stars are **not** counted as recurring usage. Every entry links to verifiable public evidence (or notes voluntary private confirmation without exposing confidential data).

**Snapshot date:** `2026-12-24`

## Summary Counts

| Category | Verified Count | Notes |
| --- | ---: | --- |
| Stars / Forks (public snapshot) | `2` / `1` | Snapshot `2026-12-24` |
| External contributors | `1` | [`@limeefun`](https://github.com/shoubhitroy-create/coverwhy/pull/2) (`--normalize-separators`, merged) |
| Local repository validations | `31` (+`5` adoption demos) | 16 Go + 15 Python validation suite, plus 5 local demo runs (`jsonl-diff`, `django-auth-adfs`, `itis-sumo`, `vaxadium`, `proteusllp-actuarial-library`) — **not** external users |
| Qualified adoption prospects (live verified) | `18` | 3 Phase 5 (`pytest-coverage-comment#185`, `axondeepseg#943`, `advent-of-code#962` unblocked on `main` pending `v0.5.1` tag) + 15 expansion batch |
| Outreach messages actually sent | `0` | Drafts prepared; external posting blocked on maintainer browser action (GitHub App token cannot post cross-repo) |
| Meaningful developer replies | `0` | Track only substantive human responses |
| Independent testers | `0` | Seeking first genuine evaluations |
| Verified external installations | `0` | Pending PyPI publication & independent tester reports |
| External repositories integrating CoverWhy | `0` | Will record workflow URL, commit SHA, and green CI run |
| Recurring external usage | `0` | Requires repeat real-world usage over time |
| Bug reports from external users | `0` | Issue #1 (`@limeefun`) resolved via PR #2 |

## Upstream Contributions (Separate from CoverWhy Adoption)

### Submitted PRs

| PR | Status (`2026-12-24`) | Notes |
| --- | --- | --- |
| [`NoFxAiOS/nofx#1579`](https://github.com/NoFxAiOS/nofx/pull/1579) | `MERGED` | Dec 18, 2026 (`78aef5f`) |
| [`Bachmann1234/diff_cover#677`](https://github.com/Bachmann1234/diff_cover/pull/677) | `OPEN` (`CLEAN`, **14/14 CI PASS**) | 0 reviews/comments; watch overlapping PR `#676` in `violations_reporter.py` |
| [`junzhengca/karibako#634`](https://github.com/junzhengca/karibako/pull/634) | `OPEN` (`UNSTABLE`) | `action_required` (awaiting maintainer workflow approval; do not ping) |
| [`Coder-s-OG-s/telesift#97`](https://github.com/Coder-s-OG-s/telesift/pull/97) | `OPEN` (`UNSTABLE`) | `action_required` (awaiting maintainer workflow approval; do not ping) |
| [`nikolaydubina/go-recipes#329`](https://github.com/nikolaydubina/go-recipes/pull/329) | `OPEN` (`UNSTABLE`) | `action_required` (awaiting maintainer workflow approval; do not ping) |
| [`NoFxAiOS/nofx#1589`](https://github.com/NoFxAiOS/nofx/pull/1589) | `OPEN` (`UNSTABLE`) | Fork-expected private chart library checkout failures + label-pr 403; CLA & Go checks pass |

### Prepared Upstream Patches (Local Only — Not Submitted)

| Target Issue | Status | Local Verification & Notes |
| --- | --- | --- |
| [`go-git/go-git#335`](https://github.com/go-git/go-git/issues/335) | `PREPARED LOCALLY` (not submitted) | `context.AfterFunc` cancellation for `git://` and `ssh://` handshakes; 9 subtests fail before fix & pass under `-race`; check with `@aayushostwal` before opening PR |
| [`go-git/go-git#845`](https://github.com/go-git/go-git/issues/845) | `PREPARED LOCALLY` (not submitted) | Send local shallow boundaries on fetches without `Depth` (`v0`/`v1`/`v2`); 10 subtests fail before fix & pass under `-race` |
| [`go-git/go-git#1838`](https://github.com/go-git/go-git/issues/1838) | `PREPARED LOCALLY` (not submitted) | SHA-1 submodules inside SHA-256 superprojects; verified against real `git --object-format=sha256` fixture under `-race` (`SubmoduleAdd` API out of scope) |
| [`coveragepy/coveragepy#2137`](https://github.com/coveragepy/coveragepy/issues/2137) | `PREPARED LOCALLY` (not submitted) | Guard `coverage/pth_file.py` with `not sys.flags.isolated`; 5 new cases pass (`ctrace`/`sysmon`); confirm design with `@nedbat` first |
| [`coveragepy/coveragepy#1093`](https://github.com/coveragepy/coveragepy/issues/1093) | `PREPARED LOCALLY` (not submitted) | Resolve relative `COVERAGE_PROCESS_START` paths against rcfile dir; 4/4 mutations killed; confirm design scope with `@nedbat` first |

## Outreach Log

*(Populated only when a message is actually posted publicly.)*

| Date | Destination | Status | Link |
| --- | --- | --- | --- |
| — | — | — | — |
