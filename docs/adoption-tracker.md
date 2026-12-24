# Adoption & Evidence Tracker

> **Strict accounting rules:**
> - **Independent adoption** covers **only** the four top-row categories below (verified independent trial, verified external installation, real external workflow integration, and verified repeated usage).
> - Local validations, demos, prospects, downloads, stars, forks, unanswered outreach, and contributor interest/PRs are tracked **separately** and **never** counted as adoption.
> - Every entry links to verifiable public evidence (or notes voluntary private confirmation without exposing confidential data).

**Snapshot date:** `2026-12-24`

## External Adoption (Target: 3 Independent Projects Repeatedly Using CoverWhy)

| Adoption Category | Verified Count | Evidence |
| --- | ---: | --- |
| Verified independent trials | `0` | None yet |
| Verified external installations | `0` | Pending PyPI publication & independent tester reports |
| Real external workflow integrations | `0` | Will record workflow URL, commit SHA, and green CI run |
| Verified repeated external usage | `0` | Requires repeat real-world usage over time |

## Non-Adoption Context (Tracked Separately — Do Not Count as Adoption)

| Category | Verified Count | Notes |
| --- | ---: | --- |
| Stars / Forks (public snapshot) | `2` / `1` | Snapshot `2026-12-24` |
| External contributors (merged) | `1` | [`@limeefun`](https://github.com/shoubhitroy-create/coverwhy/pull/2) (`--normalize-separators`, merged) |
| Active external contributor work | `2` | [`@bhumika-231206`](https://github.com/shoubhitroy-create/coverwhy/pull/18) (`--show-unchanged`, PR open, CI green); [`@tanishq-byte`](https://github.com/shoubhitroy-create/coverwhy/issues/14) (accepted issue `#14`, `--by-package` with `--diff`) |
| Local repository validations | `31` | 16 Go + 15 Python local read-only validation suite (**not** external users) |
| Deep two-revision prospect demos (local) | `5` | `snok/django-auth-adfs`, `rmoralespp/jsonl-diff`, `ITISFoundation/itis-sumo`, `mocachain/moca` (`./server/...`), `sapelyuk/ai-sdlc-factory` (`apps/worker`) — verified locally on pinned commits (**not** external users) |
| Qualified prospects (live rechecked) | `18` | Focused outreach drafts capped at the top 5 above |
| Outreach messages actually sent | `0` | Drafts held for maintainer review and approval |
| Meaningful developer replies (adoption) | `0` | None yet |
| Bug reports from external users | `0` | Issue `#1` (`@limeefun`) resolved via PR `#2` |
| Isolated smoke-test repo (own account) | `1` | [`coverwhy-baseline-smoke`](https://github.com/shoubhitroy-create/coverwhy-baseline-smoke): same-repo PR cache/artifact/REST verify passed ([`51570121989`](https://github.com/shoubhitroy-create/coverwhy-baseline-smoke/actions/runs/51570121989), [`51578088723`](https://github.com/shoubhitroy-create/coverwhy-baseline-smoke/actions/runs/51578088723)); external cross-fork PR still unverified (issue `#16`) |

## Outreach Log (Approval Required — Zero Sent)

| Date | Destination | Status | Evidence / Link |
| --- | --- | --- | --- |
| — | `snok/django-auth-adfs#349` | `DRAFT READY` (not sent) | `3fd34c7 -> d18c2e4` verified locally |
| — | `rmoralespp/jsonl-diff#93` | `DRAFT READY` (not sent) | `027e041 -> d15cfa7` verified locally |
| — | `ITISFoundation/itis-sumo#38` | `DRAFT READY` (not sent) | `91fecc5 -> 1693c80` + unit vs combined verified locally |
| — | `mocachain/moca#192` | `DRAFT READY` (not sent) | `5e009a9 -> ce16474` (`./server/...`) verified locally |
| — | `sapelyuk/ai-sdlc-factory#111` | `DRAFT READY` (not sent) | `cab8b23 -> 30564fb` (`apps/worker`) verified locally |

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
