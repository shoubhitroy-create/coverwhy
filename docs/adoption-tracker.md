# Adoption & Evidence Tracker

> **Strict accounting rules:**
> - **Independent adoption** covers **only** the four top-row categories below (verified independent trial, verified external installation, real external workflow integration, and verified repeated usage).
> - Local validations, demos, prospects, downloads, stars, forks, **sent outreach / forum posts**, unanswered threads, our own cross-fork smoke tests, and contributor interest/PRs are tracked **separately** and **never** counted as adoption.
> - Every entry links to verifiable public evidence (or notes voluntary private confirmation without exposing confidential data).

**Snapshot date:** `2026-12-25T08:53Z` (CoverWhy **`v0.6.1`** live on [PyPI](https://pypi.org/project/coverwhy/0.6.1/), [GitHub Releases](https://github.com/shoubhitroy-create/coverwhy/releases/tag/v0.6.1) @ `54b74a9`, and [GitHub Marketplace](https://github.com/marketplace/actions/coverwhy-coverage-diff) [`HTTP 200`, `id: 14106277`, ranks `#1/2` on `coverprofile`, `#12` on `coverage diff`, `#18` on `go coverage`; `categories: []` optional UI polish]; `v0.6.0` @ `506a736` intact).

## External Adoption (Targets: 10 Independent Go Users / 3 Voluntary Repeat Users)

| Adoption Category | Verified Count | Evidence |
| --- | ---: | --- |
| Verified independent trials | `0` | None yet |
| Verified external installations | `0` | `v0.6.0` published `2026-12-24`; `v0.6.1` published on PyPI `2026-12-25T06:26Z` (`publish-pypi.yml` [`51736950251`](https://github.com/shoubhitroy-create/coverwhy/actions/runs/51736950251)); awaiting independent tester reports |
| Real external workflow integrations | `0` | Will record workflow URL, commit SHA, and green CI run |
| Verified repeated external usage | `0` | Requires voluntary repeat real-world usage over time |

## Non-Adoption Context (Tracked Separately — Do Not Count as Adoption)

| Category | Verified Count | Notes |
| --- | ---: | --- |
| Stars / Forks (public snapshot) | `2` / `3` | Snapshot `2026-12-24` |
| External contributors (merged) | `1` | [`@limeefun`](https://github.com/shoubhitroy-create/coverwhy/pull/2) (`--normalize-separators`, merged) |
| Active external contributor work | `2` | [`@bhumika-231206`](https://github.com/shoubhitroy-create/coverwhy/pull/18) (`--show-unchanged`, PR open, CI green — excluded from `v0.6.0`/`v0.6.1`); [`@tanishq-byte`](https://github.com/shoubhitroy-create/coverwhy/pull/37) (issue `#14`, `feat/by-package-diff` @ `6d1b4d7`, PR open, 3 `action_required` fork CI runs safe to approve — **not** adoption) |
| Local repository validations | `31` | Separate 16 Go + 15 Python local validation benchmark (**not** external users) |
| Deep local prospect demos | `11` | Separate per-prospect demos (**not** external users; do not sum with the 31 validations). **Go (Antigravity, 7):** `octomation/go-service` (`1bd29d3 -> ef33a49`, partial packages), `wopox1337/go-rehlds-downloader` (`5f68262`, single-profile), `mocachain/moca` (`./server/...`), `stelfin/stelfin` (`b6ff14d~1 -> b6ff14d`, pure `./internal/money/... ./settlement/...`), `RIRUa/jotaro` (`74301ab -> 033de56`), `nahaktarun/godevtool` (`b3cfb54 -> dc9d8c2`), `VinuChain/VinuChain` (saved CI `cover.prof` artifacts `51676207506`, `51740436108`, `51743016225`, `coverwhy 0.6.1`). **Python (4):** `snok/django-auth-adfs`, `rmoralespp/jsonl-diff`, `ITISFoundation/itis-sumo`, `sapelyuk/ai-sdlc-factory` (`apps/worker`) |
| Targeted invitations sent (live verified) | `8` (+ `1` earlier) | **Go lane (Antigravity, 6):** `octomation/go-service#929`, `wopox1337/go-rehlds-downloader#35`, `stelfin/stelfin#114`, `DNSControl/dnscontrol#5190`, `RIRUa/jotaro#148`, `nahaktarun/godevtool#34` (plus earlier `junzhengca/karibako#457` on `2026-12-23` — frozen, do not ping). **Python/JUnit lane (Moot/ChatGPT, 2):** `MalloyTheDev/CorpusStudio#1061`, `kzarzycki/project-templates#410` (live comment `8046860147` verified `2026-12-24T21:28Z`). **No repeat invitations.** |
| Go newsletter / editorial tips sent | `2` | **Go Weekly** (`editor@cooperpress.com`, next issue Jan 8, 2027); **Applied Go Weekly** (`info@appliedgo.net`) — verified sent, `0` replies / `0` bounces at `2026-12-25T07:32Z` |
| General CI/DevOps pitches (separate GPT lane) | `3` | `Console.dev` (auto-ack), `TLDR DevOps`, `Collabnix` (replied `$300` paid guest post — **skip**) — separate lane; do not duplicate |
| Launch posts (live verified / pending / self-reported) | `1` live · `1` awaiting mod · `1` self-reported | CoverWhy Discussion `#30` verified live; Go Forum `Releases` submitted, awaiting moderation; Gophers Slack `#show-and-tell` owner self-reported (unverified, **not** adoption, do not repost) |
| Meaningful developer replies (adoption) | `0` | Checked `2026-12-25T07:32Z` — `0` replies on all 7 Go threads (`#929`, `#35`, `#114`, `#5190`, `#148`, `#34`, `#457`), Discussion `#30`, and Go Forum (`search.json?q=coverwhy` = `0` hits; newest visible topic `2026-12-20`) |
| Bug reports from external users | `0` | Issue `#1` (`@limeefun`) resolved via PR `#2` |
| Technical verification smoke repo | `1` | [`coverwhy-baseline-smoke`](https://github.com/shoubhitroy-create/coverwhy-baseline-smoke): external cross-fork PR `#3` passed ([`51631519162`](https://github.com/shoubhitroy-create/coverwhy-baseline-smoke/actions/runs/51631519162), `pull_request`, read-only permissions, `id=1509982514` vs `1510406013`, schema v2) — **technical verification only, NOT adoption** |

## Outreach & Launch Log (`2026-12-24`–`2026-12-25`, Separated by Lane)

| Date (UTC) | Lane | Destination | Status | Evidence / Link |
| --- | --- | --- | --- | --- |
| `2026-12-23` | Go (Antigravity) | [`junzhengca/karibako#457`](https://github.com/junzhengca/karibako/issues/457) | `SENT EARLIER — FROZEN` (`0` replies) | Comment by `shoubhitroy-create` on `2026-12-23` (do not ping or repost) |
| `2026-12-24T20:32Z` | Go (Antigravity) | [`octomation/go-service#929`](https://github.com/octomation/go-service/issues/929) | `SENT — FROZEN` (`0` replies) | [Comment `8045533345`](https://github.com/octomation/go-service/issues/929#issuecomment-8045533345) (do not follow up repeatedly) |
| `2026-12-24T20:32Z` | Go (Antigravity) | [`wopox1337/go-rehlds-downloader#35`](https://github.com/wopox1337/go-rehlds-downloader/issues/35) | `SENT — FROZEN` (`0` replies) | [Comment `8045547777`](https://github.com/wopox1337/go-rehlds-downloader/issues/35#issuecomment-8045547777) (do not follow up repeatedly) |
| `2026-12-24T20:33Z` | Go / Launch (Antigravity) | CoverWhy GitHub Discussions (`Announcements`) | `PUBLISHED — VERIFIED LIVE` (`0` replies) | [Discussion `#30`](https://github.com/shoubhitroy-create/coverwhy/discussions/30) (*"CoverWhy v0.6.0 is live — feedback and trial thread"*) |
| `2026-12-24` | Go / Launch (Antigravity) | [Go Forum `Releases`](https://forum.golangbridge.org/c/releases/6) | `SUBMITTED — AWAITING MODERATION` | Owner-reported submission; not yet publicly verified (`0` hits at `2026-12-25T07:32Z`; newest visible topic `2026-12-20`) |
| `2026-12-25` | Go / Launch (Owner) | Gophers Slack `#show-and-tell` | `OWNER SELF-REPORTED — UNVERIFIED` | Owner reports posting personally; **not** verified externally, **not** adoption — do not repost or target same audience |
| `2026-12-24T21:27Z` | Python/JUnit (Moot/ChatGPT) | [`MalloyTheDev/CorpusStudio#1061`](https://github.com/MalloyTheDev/CorpusStudio/issues/1061) | `SENT — FROZEN` | [Comment `8046837724`](https://github.com/MalloyTheDev/CorpusStudio/issues/1061#issuecomment-8046837724) (Moot's Python coverage.py JSON lane; do not repost) |
| `2026-12-24T21:28Z` | Python/JUnit (Moot/ChatGPT) | [`kzarzycki/project-templates#410`](https://github.com/kzarzycki/project-templates/issues/410) | `SENT — FROZEN` | Moot's automated post was denied; verified live comment exists at [Comment `8046860147`](https://github.com/kzarzycki/project-templates/issues/410#issuecomment-8046860147) (do not repost) |
| `2026-12-24T22:11Z` | Go (Antigravity) | [`stelfin/stelfin#114`](https://github.com/stelfin/stelfin/issues/114) | `SENT — FROZEN` (`0` replies) | [Comment `8047816805`](https://github.com/stelfin/stelfin/issues/114#issuecomment-8047816805) (local demo: `b6ff14d~1 -> b6ff14d`, pure `./internal/money/... ./settlement/...`) |
| `2026-12-24T22:11Z` | Go (Antigravity) | [`DNSControl/dnscontrol#5190`](https://github.com/DNSControl/dnscontrol/issues/5190) | `SENT — FROZEN` (`0` replies) | [Comment `8047828863`](https://github.com/DNSControl/dnscontrol/issues/5190#issuecomment-8047828863) (uses `@chicks-net`'s reported counts, not rerun locally) |
| `2026-12-24T22:12Z` | Go (Antigravity) | [`RIRUa/jotaro#148`](https://github.com/RIRUa/jotaro/issues/148) | `SENT — FROZEN` (`0` replies) | [Comment `8047839075`](https://github.com/RIRUa/jotaro/issues/148#issuecomment-8047839075) (local demo: `74301ab -> 033de56`, exact `ci.yml` command) |
| `2026-12-24T22:12Z` | Go (Antigravity) | [`nahaktarun/godevtool#34`](https://github.com/nahaktarun/godevtool/issues/34) | `SENT — FROZEN` (`0` replies) | [Comment `8047847745`](https://github.com/nahaktarun/godevtool/issues/34#issuecomment-8047847745) (local demo: `b3cfb54 -> dc9d8c2`, raw & `--exclude '*/examples/*'`) |
| `2026-12-24T22:24Z` | General CI/DevOps (GPT) | `Console.dev` | `SENT` (separate lane) | Verified sent; automated receipt ack received (GPT's lane — do not duplicate) |
| `2026-12-24T22:26Z` | General CI/DevOps (GPT) | `TLDR DevOps` | `SENT` (separate lane) | Verified sent (GPT's lane — do not duplicate) |
| `2026-12-25T05:13Z` | General CI/DevOps (GPT) | `Collabnix` | `REPLIED — $300 PAID (SKIP)` | Replied `2026-12-24 22:46 PST` requiring `$300` paid guest post; skip under `$0` rule (GPT's lane — do not contact or pay) |
| `2026-12-24T22:27Z` | Go (Antigravity) | [Go Weekly](https://golangweekly.com/) (`editor@cooperpress.com`) | `SENT — AWAITING EDITORIAL` | Editorial link tip for Jan 8, 2027 issue; real `jotaro` & `godevtool` evidence; no bounce |
| `2026-12-24T22:27Z` | Go (Antigravity) | [Applied Go Weekly](https://newsletter.appliedgo.net/archive) (`info@appliedgo.net`) | `SENT — AWAITING EDITORIAL` | Editorial tool tip; real `jotaro` & `godevtool` evidence; no bounce |
| — | Go (Antigravity) | [`VinuChain/VinuChain#31`](https://github.com/VinuChain/VinuChain/issues/31) | `QUALIFIED — OWNER GH COMMENT ONLY` | Real CI `cover.prof` artifact repro (`coverwhy 0.6.1`): `7293/19967 -> 7278/19967` (`-15`, `scope_changed: false`) + surfaces 4th varying file `evmcore/tx_pool.go` (`51676207506` vs `51743016225`); App token `403`, no cold email (`hello@vinuchain.org` excluded) |
| — | Go (Antigravity) | [`rknightion/openbao-plugin-secrets-github#415`](https://github.com/rknightion/openbao-plugin-secrets-github/issues/415) | `QUALIFIED — OWNER GH COMMENT ONLY` | Wants zero-token, `contents: read`, `env:`-bound Action for 3 OpenBao Go plugin repos; `AGENTS.md` welcomes agents; `m7kni.io/contact/` directs feedback to GH issues only; App token `403` |
| — | Go (Antigravity) | [`rpf3/sqlfmt#237`](https://github.com/rpf3/sqlfmt/issues/237) | `MEDIUM — STALE (8 MO) / OWNER GH ONLY` | Evaluating coverage trend tracking; last push `2026-04-06` |
| — | Go (Antigravity) | [`roshankumar0036singh/gographctx#86`](https://github.com/roshankumar0036singh/gographctx/issues/86) | `LOW-MEDIUM — SWOC CLAIMED` | Coverage track already claimed under SWOC; Discussions enabled (App `403`) |
| — | Go (Antigravity) | [`popey/gitafix#33`](https://github.com/popey/gitafix/issues/33) | `BLOCKED — 403 DENIED` | Explicitly denied Moot's post; do not retry or bypass |
| — | Go (Antigravity) | [`Emin-ACIKGOZ/scbake#242`](https://github.com/Emin-ACIKGOZ/scbake/issues/242) | `BLOCKED — GITHUB APP 403` | VM token lacks external repo comment permission; skipped without bypassing |
| — | Go (Antigravity) | [`nacx/dayplan#14`](https://github.com/nacx/dayplan/issues/14) | `BLOCKED — GITHUB APP 403` | VM token lacks external repo comment permission; skipped without bypassing |
| — | Go (Antigravity) | [`omarmaarouf18/weft#38`](https://github.com/omarmaarouf18/weft/issues/38) | `BLOCKED — GITHUB APP 403` | VM token lacks external repo comment permission; skipped without bypassing |
| — | Go (Antigravity) | [`cacack/my-family#1645`](https://github.com/cacack/my-family/issues/1645) | `QUALIFIED — BLOCKED BY GH APP 403` | High fit (denominator shift + bash `tail -1` bug); no non-GH channel; not posted |
| — | Go (Antigravity) | [`awslabs/ferret-scan#1092`](https://github.com/awslabs/ferret-scan/issues/1092) | `QUALIFIED — BLOCKED BY GH APP 403` | High fit (manual `-coverpkg=./...` diffs, *"nothing leaves your host"*); not posted |
| — | Go (Antigravity) | [`mmianl/terraform-provider-powerdns#135`](https://github.com/mmianl/terraform-provider-powerdns/issues/135) | `QUALIFIED — BLOCKED BY GH APP 403` | High fit (wants accidental test-removal delta alert without Codecov); not posted |
| — | Go (Antigravity) | [`go-gremlins/gremlins#396`](https://github.com/go-gremlins/gremlins/issues/396) | `QUALIFIED — CONDITIONAL` | Assigned to `@matuszeg`; exact 100% check + Discussions available; not posted |
| — | Go (Antigravity) | [`abordage/awesome-go`](https://github.com/abordage/awesome-go) | `ELIGIBLE — BLOCKED BY GH APP 403` | No `go.mod`/age/star gate; `repositories.yaml` 61-char entry verified, but fork API returned `403` (not retried) |
| — | Go (Antigravity) | [`awelist/awesome-go`](https://github.com/awelist/awesome-go) | `PASSIVE — BLOCKED BY GH APP 403` | `10` stars, pushed `2026-12-07`, AI-permissive `CONTRIBUTING.md`; manual PR only |
| — | Go (Antigravity) | [Cup o' Go](https://cupogo.dev/) (`news@cupogo.dev`) | `HUMAN-ONLY — NOT SENT` | Active Lightning Round (E179/E185 strongly oppose agent-written outreach); only send personally if desired |
| — | Go (Antigravity) | [`r/golang` `Small Projects`](https://www.reddit.com/r/golang/) | `NEEDS OWNER ACCOUNT/UI` | Rule 9 allows Go-targeted dev tools; Rule 12 bans AI-generated posts/comments |
| — | Go (Antigravity) | Owner-only active Go venues (Round 3) | `NEEDS OWNER ACCOUNT` | [Discord Gophers](https://discord.com/invite/golang), [Golang Reston](https://www.meetup.com/golang-reston/) (online `2027-01-20`/`02-17`/`03-17`), [`golang-nuts`](https://groups.google.com/g/golang-nuts) (technical thread only), [DEV `#go`](https://dev.to/t/go), [Gophercamp.cz 2027](https://sessionize.com/gophercamp27/) (CFP closes `2027-02-28`), [GopherCon SA 2027](https://gopherconf.co.za/) (CFP open), [GopherCon 2027](https://www.gophercon.com/) (CFP opens `2027-01-18`), [GopherCon Europe 2027](https://www.gophercon.eu/) (agent-friendly; CFP not yet open) |
| — | Go (Antigravity) | [`ropehapi/mtg-decklogger#23`](https://github.com/ropehapi/mtg-decklogger/issues/23) | `ON HOLD — PREREQUISITE #14 OPEN` | Wait until `[CI-01]` (`#14`) lands |
| — | Go (Antigravity) | `avelino/awesome-go` / `floatdrop/awesome-go` | `INELIGIBLE — SKIPPED` | `avelino`: needs `go.mod`, `pkg.go.dev`, 5 mo; `floatdrop`: needs 90d, 200 stars, Go/`go.mod` |
| — | Python/JUnit (Moot/ChatGPT) | [`ITISFoundation/itis-sumo#38`](https://github.com/ITISFoundation/itis-sumo/issues/38) | `SHORTLIST` | Python pure line coverage, Codecov commented out (not contacted) |
| — | Python/JUnit (Moot/ChatGPT) | [`rmoralespp/jsonl-diff#93`](https://github.com/rmoralespp/jsonl-diff/issues/93) | `SHORTLIST` | Python, updated `2026-12-23`, `branch = true` caveat (not contacted) |
| — | Go (Antigravity) | [`mocachain/moca#192`](https://github.com/mocachain/moca/issues/192) | `DEPRIORITIZED` | Primarily needs a Codecov upload decision rather than coverage-delta analysis |
| — | Python/JUnit (Moot/ChatGPT) | [`snok/django-auth-adfs#349`](https://github.com/snok/django-auth-adfs/issues/349) | `LOW RECENCY` | Older thread (`2025-03-20`); not in first batch |

## Upstream Contributions (Separate from CoverWhy Adoption)

### Submitted PRs

| PR | Status (`2026-12-25`) | Notes |
| --- | --- | --- |
| [`NoFxAiOS/nofx#1579`](https://github.com/NoFxAiOS/nofx/pull/1579) | `MERGED` | Dec 18, 2026 (`78aef5f`) |
| [`nikolaydubina/go-recipes#329`](https://github.com/nikolaydubina/go-recipes/pull/329) | `MERGED` | `2026-12-24T08:42:29Z` by `@nikolaydubina` (`e44e023`) — resource listing, **not** adoption |
| [`Bachmann1234/diff_cover#677`](https://github.com/Bachmann1234/diff_cover/pull/677) | `OPEN` (`CLEAN`, **14/14 CI PASS**) | 0 reviews/comments; watch overlapping PR `#676` in `violations_reporter.py` |
| [`junzhengca/karibako#634`](https://github.com/junzhengca/karibako/pull/634) | `OPEN` (`UNSTABLE`) | `action_required` (awaiting maintainer workflow approval; do not ping) |
| [`Coder-s-OG-s/telesift#97`](https://github.com/Coder-s-OG-s/telesift/pull/97) | `OPEN` (`UNSTABLE`) | `action_required` (awaiting maintainer workflow approval; do not ping) |
| [`NoFxAiOS/nofx#1589`](https://github.com/NoFxAiOS/nofx/pull/1589) | `OPEN` (`UNSTABLE`) | Fork-expected private chart library checkout failures + label-pr 403; CLA & Go checks pass |

### Prepared Upstream Patches (Local Only — Not Submitted)

| Target Issue | Status | Local Verification & Notes |
| --- | --- | --- |
| [`go-git/go-git#335`](https://github.com/go-git/go-git/issues/335) | `PREPARED LOCALLY` (not submitted) | `context.AfterFunc` cancellation for `git://` and `ssh://` handshakes; 9 subtests fail before fix & pass under `-race`; check with `@aayushostwal` before opening PR |
| [`go-git/go-git#845`](https://github.com/go-git/go-git/issues/845) | `PREPARED LOCALLY` (not submitted) | Send local shallow boundaries on fetches without `Depth` (`v0`/`v1`/`v2`); 10 subtests fail before fix & pass under `-race` |
| [`go-git/go-git#1838`](https://github.com/go-git/go-git/issues/1838) | `PREPARED LOCALLY` (not submitted) | SHA-1 submodules inside SHA-256 superprojects; verified against real `git --object-format=sha256` fixture under `-race` (`SubmoduleAdd` API out of scope) |
| [`coveragepy/coveragepy#2137`](https://github.com/coveragepy/coveragepy/issues/2137) | `PREPARED LOCALLY` (not submitted) | Guard `coverage/pth_file.py` with `not sys.flags.isolated`; 5 new cases pass (`ctrace`/`sysmon`); confirm design with `@nedbat` first |
| [`coveragepy/coveragepy#1093`](https://github.com/coveragepy/coveragepy/issues/1093) | `PREPARED LOCALLY` (not submitted) | Resolve relative `COVERAGE_PROCESS_START` paths against rcfile dir; 4/4 mutations killed; confirm design scope with `@nedbat` first |
