# Adoption & Evidence Tracker

> **Strict accounting rules:**
> - **Independent adoption** covers **only** the four top-row categories below (verified independent trial, verified external installation, real external workflow integration, and verified repeated usage).
> - Local validations, demos, prospects, downloads, stars, forks, **sent outreach / forum posts**, unanswered threads, our own cross-fork smoke tests, and contributor interest/PRs are tracked **separately** and **never** counted as adoption.
> - Every entry links to verifiable public evidence (or notes voluntary private confirmation without exposing confidential data).

**Snapshot date:** `2026-12-24` (CoverWhy **`v0.6.0`** live on [PyPI](https://pypi.org/project/coverwhy/0.6.0/) & [GitHub Releases](https://github.com/shoubhitroy-create/coverwhy/releases/tag/v0.6.0); `main` @ `99d92a5`).

## External Adoption (Targets: 5 Independent Trials / 2 Voluntary Repeat Users)

| Adoption Category | Verified Count | Evidence |
| --- | ---: | --- |
| Verified independent trials | `0` | None yet |
| Verified external installations | `0` | `v0.6.0` published on PyPI `2026-12-24`; awaiting independent tester reports |
| Real external workflow integrations | `0` | Will record workflow URL, commit SHA, and green CI run |
| Verified repeated external usage | `0` | Requires voluntary repeat real-world usage over time |

## Non-Adoption Context (Tracked Separately — Do Not Count as Adoption)

| Category | Verified Count | Notes |
| --- | ---: | --- |
| Stars / Forks (public snapshot) | `2` / `3` | Snapshot `2026-12-24` |
| External contributors (merged) | `1` | [`@limeefun`](https://github.com/shoubhitroy-create/coverwhy/pull/2) (`--normalize-separators`, merged) |
| Active external contributor work | `2` | [`@bhumika-231206`](https://github.com/shoubhitroy-create/coverwhy/pull/18) (`--show-unchanged`, PR open, CI green — excluded from `v0.6.0`); [`@tanishq-byte`](https://github.com/shoubhitroy-create/coverwhy/issues/14) (accepted issue `#14`, `--by-package` with `--diff` — untouched) |
| Local repository validations | `31` | 16 Go + 15 Python local read-only validation suite (**not** external users) |
| Deep local prospect demos | `10` | **Go (Antigravity):** `octomation/go-service` (`1bd29d3 -> ef33a49`, partial packages), `wopox1337/go-rehlds-downloader` (`5f68262`, single-profile), `mocachain/moca` (`./server/...`), `stelfin/stelfin` (`b6ff14d~1 -> b6ff14d`, pure `./internal/money/... ./settlement/...`), `RIRUa/jotaro` (`74301ab -> 033de56`), `nahaktarun/godevtool` (`b3cfb54 -> dc9d8c2`). **Python:** `snok/django-auth-adfs`, `rmoralespp/jsonl-diff`, `ITISFoundation/itis-sumo`, `sapelyuk/ai-sdlc-factory` (`apps/worker`) — verified locally (**not** external users) |
| Targeted invitations sent (live verified) | `8` | **Go lane (Antigravity, 6):** `octomation/go-service#929`, `wopox1337/go-rehlds-downloader#35`, `stelfin/stelfin#114`, `DNSControl/dnscontrol#5190`, `RIRUa/jotaro#148`, `nahaktarun/godevtool#34`. **Python/JUnit lane (Moot/ChatGPT, 2):** `MalloyTheDev/CorpusStudio#1061`, `kzarzycki/project-templates#410` (automated post denied; live comment `8046860147` verified `2026-12-24T21:28Z`). **No repeat invitations.** |
| Launch posts (live verified / pending) | `1` live · `1` awaiting mod | CoverWhy Discussion `#30` verified live; Go Forum `Releases` submitted, awaiting moderation |
| Meaningful developer replies (adoption) | `0` | Checked `2026-12-24T22:14Z` — `0` replies on all 6 Go threads and Discussion `#30` |
| Bug reports from external users | `0` | Issue `#1` (`@limeefun`) resolved via PR `#2` |
| Technical verification smoke repo | `1` | [`coverwhy-baseline-smoke`](https://github.com/shoubhitroy-create/coverwhy-baseline-smoke): external cross-fork PR `#3` passed ([`51631519162`](https://github.com/shoubhitroy-create/coverwhy-baseline-smoke/actions/runs/51631519162), `pull_request`, read-only permissions, `id=1509982514` vs `1510406013`, schema v2) — **technical verification only, NOT adoption** |

## Outreach & Launch Log (`2026-12-24`, Separated by Lane)

| Date (UTC) | Lane | Destination | Status | Evidence / Link |
| --- | --- | --- | --- | --- |
| `2026-12-24T20:32Z` | Go (Antigravity) | [`octomation/go-service#929`](https://github.com/octomation/go-service/issues/929) | `SENT — VERIFIED LIVE` (`0` replies) | [Comment `8045533345`](https://github.com/octomation/go-service/issues/929#issuecomment-8045533345) (do not follow up repeatedly) |
| `2026-12-24T20:32Z` | Go (Antigravity) | [`wopox1337/go-rehlds-downloader#35`](https://github.com/wopox1337/go-rehlds-downloader/issues/35) | `SENT — VERIFIED LIVE` (`0` replies) | [Comment `8045547777`](https://github.com/wopox1337/go-rehlds-downloader/issues/35#issuecomment-8045547777) (do not follow up repeatedly) |
| `2026-12-24T20:33Z` | Go / Launch (Antigravity) | CoverWhy GitHub Discussions (`Announcements`) | `PUBLISHED — VERIFIED LIVE` (`0` replies) | [Discussion `#30`](https://github.com/shoubhitroy-create/coverwhy/discussions/30) (*"CoverWhy v0.6.0 is live — feedback and trial thread"*) |
| `2026-12-24` | Go / Launch (Antigravity) | [Go Forum `Releases`](https://forum.golangbridge.org/c/releases/6) | `SUBMITTED — AWAITING MODERATION` | Owner-reported submission; not yet publicly verified (`0` hits in `6.json` at `22:14Z`) |
| `2026-12-24T21:27Z` | Python/JUnit (Moot/ChatGPT) | [`MalloyTheDev/CorpusStudio#1061`](https://github.com/MalloyTheDev/CorpusStudio/issues/1061) | `SENT — VERIFIED LIVE` | [Comment `8046837724`](https://github.com/MalloyTheDev/CorpusStudio/issues/1061#issuecomment-8046837724) (Moot's Python coverage.py JSON lane; do not follow up repeatedly) |
| `2026-12-24T21:28Z` | Python/JUnit (Moot/ChatGPT) | [`kzarzycki/project-templates#410`](https://github.com/kzarzycki/project-templates/issues/410) | `APPROVED; AUTOMATED POST DENIED — LIVE COMMENT VERIFIED` | Moot's automated post was denied by GitHub; verified live comment by `shoubhitroy-create` exists at [Comment `8046860147`](https://github.com/kzarzycki/project-templates/issues/410#issuecomment-8046860147) (do not repost) |
| `2026-12-24T22:11Z` | Go (Antigravity) | [`stelfin/stelfin#114`](https://github.com/stelfin/stelfin/issues/114) | `SENT — VERIFIED LIVE` (`0` replies) | [Comment `8047816805`](https://github.com/stelfin/stelfin/issues/114#issuecomment-8047816805) (local demo: `b6ff14d~1 -> b6ff14d`, pure `./internal/money/... ./settlement/...`; do not repost) |
| `2026-12-24T22:11Z` | Go (Antigravity) | [`DNSControl/dnscontrol#5190`](https://github.com/DNSControl/dnscontrol/issues/5190) | `SENT — VERIFIED LIVE` (`0` replies) | [Comment `8047828863`](https://github.com/DNSControl/dnscontrol/issues/5190#issuecomment-8047828863) (uses `@chicks-net`'s reported counts, not rerun locally; do not repost) |
| `2026-12-24T22:12Z` | Go (Antigravity) | [`RIRUa/jotaro#148`](https://github.com/RIRUa/jotaro/issues/148) | `SENT — VERIFIED LIVE` (`0` replies) | [Comment `8047839075`](https://github.com/RIRUa/jotaro/issues/148#issuecomment-8047839075) (local demo: `74301ab -> 033de56`, exact `ci.yml` command; do not repost) |
| `2026-12-24T22:12Z` | Go (Antigravity) | [`nahaktarun/godevtool#34`](https://github.com/nahaktarun/godevtool/issues/34) | `SENT — VERIFIED LIVE` (`0` replies) | [Comment `8047847745`](https://github.com/nahaktarun/godevtool/issues/34#issuecomment-8047847745) (local demo: `b3cfb54 -> dc9d8c2`, raw & `--exclude '*/examples/*'`; do not repost) |
| — | Go (Antigravity) | [`ropehapi/mtg-decklogger#23`](https://github.com/ropehapi/mtg-decklogger/issues/23) | `ON HOLD — PREREQUISITE #14 OPEN` | Wait until `[CI-01]` (`#14`) lands before posting |
| — | Python/JUnit (Moot/ChatGPT) | [`ITISFoundation/itis-sumo#38`](https://github.com/ITISFoundation/itis-sumo/issues/38) | `SHORTLIST` | Python pure line coverage, Codecov commented out (not contacted) |
| — | Python/JUnit (Moot/ChatGPT) | [`rmoralespp/jsonl-diff#93`](https://github.com/rmoralespp/jsonl-diff/issues/93) | `SHORTLIST` | Python, updated `2026-12-23`, `branch = true` caveat (not contacted) |
| — | Go (Antigravity) | [`mocachain/moca#192`](https://github.com/mocachain/moca/issues/192) | `DEPRIORITIZED` | Primarily needs a Codecov upload decision rather than coverage-delta analysis |
| — | Python/JUnit (Moot/ChatGPT) | [`snok/django-auth-adfs#349`](https://github.com/snok/django-auth-adfs/issues/349) | `LOW RECENCY` | Older thread (`2025-03-20`); not in first batch |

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
