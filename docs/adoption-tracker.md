# Adoption & Evidence Tracker

> **Strict accounting rules:**
> - **Independent adoption** covers **only** the four top-row categories below (verified independent trial, verified external installation, real external workflow integration, and verified repeated usage).
> - Local validations, demos, prospects, downloads, stars, forks, **sent outreach / forum posts**, unanswered threads, our own cross-fork smoke tests, and contributor interest/PRs are tracked **separately** and **never** counted as adoption.
> - Every entry links to verifiable public evidence (or notes voluntary private confirmation without exposing confidential data).

**Snapshot date:** `2026-12-25T16:38Z` (CoverWhy **`v0.6.2`** live on [PyPI](https://pypi.org/project/coverwhy/0.6.2/) [`['0.6.0', '0.6.1', '0.6.2']`], [GitHub Releases](https://github.com/shoubhitroy-create/coverwhy/releases/tag/v0.6.2) @ `bc50f37`, and [GitHub Marketplace](https://github.com/marketplace/actions/coverwhy-coverage-diff) [`HTTP 200`, `latestRelease: v0.6.2`, categories **`Code quality` + `Testing`** live]; PR `#47` `926017c` [121-entry Go pipeline], PR `#48` `55c080b` [all active docs & `8` `examples/*.yml` updated to `v0.6.2` `bc50f37e`]; `v0.6.1` @ `54b74a9` & `v0.6.0` @ `506a736` intact).

## External Adoption (Targets: 10 Independent Go Users / 3 Voluntary Repeat Users)

| Adoption Category | Verified Count | Evidence |
| --- | ---: | --- |
| Verified independent trials | `0` | None yet |
| Verified external installations | `0` | `v0.6.0` (`2026-12-24`), `v0.6.1` (`2026-12-25T06:26Z`), `v0.6.2` (`2026-12-25T15:55:59Z`, PyPI `16:03:38Z`); awaiting independent tester reports |
| Real external workflow integrations | `0` | Will record workflow URL, commit SHA, and green CI run |
| Verified repeated external usage | `0` | Requires voluntary repeat real-world usage over time |

## Non-Adoption Context (Tracked Separately — Do Not Count as Adoption)

| Category | Verified Count | Notes |
| --- | ---: | --- |
| Stars / Forks (public snapshot) | `2` / `3` | Snapshot `2026-12-25` |
| External contributors (merged) | `1` | [`@limeefun`](https://github.com/shoubhitroy-create/coverwhy/pull/2) (`--normalize-separators`, merged) |
| Active external contributor work | `2` | [`@bhumika-231206`](https://github.com/shoubhitroy-create/coverwhy/pull/18) (`--show-unchanged`, PR open, CI green — excluded from `v0.6.0`–`v0.6.2`); [`@tanishq-byte`](https://github.com/shoubhitroy-create/coverwhy/pull/37) (issue `#14`, `feat/by-package-diff` @ `6d1b4d7`, PR open, 3 `action_required` fork CI runs safe to approve — **not** adoption) |
| Local repository validations | `31` | Separate 16 Go + 15 Python local validation benchmark (**not** external users) |
| Deep local prospect / artifact demos | `15`+ | Separate local reproductions (**not** external users; do not sum with the 31 validations). Wave 2 verified live artifacts on `coverwhy==0.6.2` (`threshold-network/keep-core`, `keeyangyy/reasonix-studio`, `GrayCodeAI/reflect`, `helm-semver#2`, `go-python/gopy`, `curio`, `Memoh`, `Twigpine/zero`). Published Go case studies include [`go-ci-artifacts-trio.md`](case-studies/go-ci-artifacts-trio.md) |
| Qualified Go prospect pipelines | `121` + `25` (`+12` reserve) | Wave 1: `121` net-new in [`go-prospect-pipeline.md`](go-prospect-pipeline.md). Wave 2 (`v0.6.2`): curated **`25`** (`18` `qualified` + top `7` `conditional`, plus `12` reserve = `37` distinct) in [`go-prospects-wave2-v062.md`](go-prospects-wave2-v062.md) — **all unsent / owner-account-only, NOT adoption** |
| Targeted invitations sent (live verified) | `17` (`15` open silent · `1` closed no-use · `1` declined) | **Go lane (Antigravity, `11` total: `10` open silent + `1` closed no-use):** `octomation/go-service#929`, `wopox1337/go-rehlds-downloader#35`, `stelfin/stelfin#114`, `DNSControl/dnscontrol#5190`, `RIRUa/jotaro#148`, `nahaktarun/godevtool#34`, `VinuChain/VinuChain#31` (`8063397040`), `provlift/provlift#41` (`8063403234`), **`rhysmcneill/helm-semver#2` (`8070935959` — reconciled live `16:19:39Z`, do NOT double-post; `ssmctl` untouched)**, earlier `junzhengca/karibako#457` (`2026-12-23`), plus **`karan-banwasi/Patchwork#127` (`8064594096` — closed `completed` via PR `#130` `8f695a3`, no CoverWhy use verified)**. **Python/JUnit lane (ChatGPT/Moot, `6` total: `5` open silent + `1` declined):** `MalloyTheDev/CorpusStudio#1061`, `kzarzycki/project-templates#410` (`8046860147`), `hffgzktbcc-blip/deckstream#84` (`8063599115`), `aristanetworks/anta#1991` (`8063633890`), `falbany/STDF-Viewer-NG#39` (`8064634781`), plus `idanmoradarthas/DataScienceUtils#171` (`8063383094` — **declined** `8063614089`, permanent exclude). **No repeat invitations.** |
| Go newsletter / editorial tips sent | `2` | **Go Weekly** (`editor@cooperpress.com`, next issue Jan 8, 2027); **Applied Go Weekly** (`info@appliedgo.net`) — verified sent, `0` replies / `0` bounces at `2026-12-25T16:28Z` |
| Python editorial submissions (Moot lane) | `2` | [`chinesehuazhou/python-weekly#170`](https://github.com/chinesehuazhou/python-weekly/issues/170) (**deferred** — repo at `2★`, invited to re-ping later); [`savannahostrowski/coredispatch.xyz#98`](https://github.com/savannahostrowski/coredispatch.xyz/issues/98) (open, `0c`) |
| General CI/DevOps pitches (separate Claude/GPT lane) | `3` | `Console.dev` (auto-ack), `TLDR DevOps`, `Collabnix` (replied `$300` paid guest post — **skip**) — separate lane; do not duplicate |
| Launch posts (live verified / pending / self-reported) | `1` live · `1` awaiting mod · `1` self-reported | CoverWhy Discussion `#30` verified live; Go Forum `Releases` submitted, awaiting moderation (`0` hits at `2026-12-25T16:28Z`); Gophers Slack `#show-and-tell` owner self-reported (unverified, **not** adoption, do not repost) |
| Meaningful developer replies (adoption) | `0` (`1` polite decline · `1` closed no-use) | Checked `2026-12-25T16:28Z` — `0` interest/trials/questions on all **10** open Go threads, Discussion `#30`, and Go Forum (`0` hits). `Patchwork#127` closed `completed` via PR `#130` (`8f695a3`) with `0` mentions of CoverWhy. `DataScienceUtils#171` (Python) politely declined (`8063614089`). `TheJambo/awesome-testing#628` declined `2026-12-24` (no-duplicate rule) |
| Bug reports from external users | `0` | Issue `#1` (`@limeefun`) resolved via PR `#2` |
| Technical verification smoke repo | `1` | [`coverwhy-baseline-smoke`](https://github.com/shoubhitroy-create/coverwhy-baseline-smoke): external cross-fork PR `#3` passed ([`51631519162`](https://github.com/shoubhitroy-create/coverwhy-baseline-smoke/actions/runs/51631519162), `pull_request`, read-only permissions, `id=1509982514` vs `1510406013`, schema v2) — **technical verification only, NOT adoption** |

## Outreach & Launch Log (`2026-12-24`–`2026-12-25`, Separated by Lane)

| Date (UTC) | Lane | Destination | Status | Evidence / Link |
| --- | --- | --- | --- | --- |
| `2026-12-23` | Go (Antigravity) | [`junzhengca/karibako#457`](https://github.com/junzhengca/karibako/issues/457) | `SENT EARLIER — FROZEN` (`0` replies) | Comment by `shoubhitroy-create` on `2026-12-23` (do not ping or repost) |
| `2026-12-24T20:32Z` | Go (Antigravity) | [`octomation/go-service#929`](https://github.com/octomation/go-service/issues/929) | `SENT — FROZEN` (`0` replies) | [Comment `8045533345`](https://github.com/octomation/go-service/issues/929#issuecomment-8045533345) (do not follow up repeatedly) |
| `2026-12-24T20:32Z` | Go (Antigravity) | [`wopox1337/go-rehlds-downloader#35`](https://github.com/wopox1337/go-rehlds-downloader/issues/35) | `SENT — FROZEN` (`0` replies) | [Comment `8045547777`](https://github.com/wopox1337/go-rehlds-downloader/issues/35#issuecomment-8045547777) (do not follow up repeatedly) |
| `2026-12-24T20:33Z` | Go / Launch (Antigravity) | CoverWhy GitHub Discussions (`Announcements`) | `PUBLISHED — VERIFIED LIVE` (`0` replies) | [Discussion `#30`](https://github.com/shoubhitroy-create/coverwhy/discussions/30) (*"CoverWhy v0.6.0 is live — feedback and trial thread"*) |
| `2026-12-24` | Go / Launch (Antigravity) | [Go Forum `Releases`](https://forum.golangbridge.org/c/releases/6) | `SUBMITTED — AWAITING MODERATION` | Owner-reported submission; not yet publicly verified (`0` hits at `2026-12-25T16:28Z`) |
| `2026-12-25` | Go / Launch (Owner) | Gophers Slack `#show-and-tell` | `OWNER SELF-REPORTED — UNVERIFIED` | Owner reports posting personally; **not** verified externally, **not** adoption — do not repost or target same audience |
| `2026-12-24T21:27Z` | Python/JUnit (Moot/ChatGPT) | [`MalloyTheDev/CorpusStudio#1061`](https://github.com/MalloyTheDev/CorpusStudio/issues/1061) | `SENT — FROZEN` (`0` replies) | [Comment `8046837724`](https://github.com/MalloyTheDev/CorpusStudio/issues/1061#issuecomment-8046837724) (Moot's Python coverage.py JSON lane; do not repost) |
| `2026-12-24T21:28Z` | Python/JUnit (Moot/ChatGPT) | [`kzarzycki/project-templates#410`](https://github.com/kzarzycki/project-templates/issues/410) | `SENT — FROZEN` (`0` replies) | Moot's automated post was denied; verified live comment exists at [Comment `8046860147`](https://github.com/kzarzycki/project-templates/issues/410#issuecomment-8046860147) (do not repost) |
| `2026-12-25T10:32Z` | Python/JUnit (Moot/ChatGPT) | [`hffgzktbcc-blip/deckstream#84`](https://github.com/hffgzktbcc-blip/deckstream/issues/84) | `SENT — FROZEN` (`0` replies) | [Comment `8063599115`](https://github.com/hffgzktbcc-blip/deckstream/issues/84#issuecomment-8063599115) (Python lane; do not repost) |
| `2026-12-25T10:34Z` | Python/JUnit (Moot/ChatGPT) | [`aristanetworks/anta#1991`](https://github.com/aristanetworks/anta/issues/1991) | `SENT — FROZEN` (`0` replies) | [Comment `8063633890`](https://github.com/aristanetworks/anta/issues/1991#issuecomment-8063633890) (Python lane; do not repost) |
| `2026-12-25T11:25Z` | Python/JUnit (Moot/ChatGPT) | [`falbany/STDF-Viewer-NG#39`](https://github.com/falbany/STDF-Viewer-NG/issues/39) | `SENT — FROZEN` (`0` replies) | [Comment `8064634781`](https://github.com/falbany/STDF-Viewer-NG/issues/39#issuecomment-8064634781) (Python lane; do not repost) |
| `2026-12-25T10:55Z` | Python/JUnit (Moot/ChatGPT) | [`chinesehuazhou/python-weekly#170`](https://github.com/chinesehuazhou/python-weekly/issues/170) | `DEFERRED — 2 STARS` | Closed `completed` ([`8064052158`](https://github.com/chinesehuazhou/python-weekly/issues/170#issuecomment-8064052158)); editorial deferral until repo has more stars (not adoption) |
| `2026-12-25T11:13Z` | Python/JUnit (Moot/ChatGPT) | [`savannahostrowski/coredispatch.xyz#98`](https://github.com/savannahostrowski/coredispatch.xyz/issues/98) | `OPEN — AWAITING EDITORIAL` | Python editorial submission (`0` comments; Moot's lane) |
| `2026-12-24T22:11Z` | Go (Antigravity) | [`stelfin/stelfin#114`](https://github.com/stelfin/stelfin/issues/114) | `SENT — FROZEN` (`0` replies) | [Comment `8047816805`](https://github.com/stelfin/stelfin/issues/114#issuecomment-8047816805) (local demo: `b6ff14d~1 -> b6ff14d`, pure `./internal/money/... ./settlement/...`) |
| `2026-12-24T22:11Z` | Go (Antigravity) | [`DNSControl/dnscontrol#5190`](https://github.com/DNSControl/dnscontrol/issues/5190) | `SENT — FROZEN` (`0` replies) | [Comment `8047828863`](https://github.com/DNSControl/dnscontrol/issues/5190#issuecomment-8047828863) (uses `@chicks-net`'s reported counts, not rerun locally) |
| `2026-12-24T22:12Z` | Go (Antigravity) | [`RIRUa/jotaro#148`](https://github.com/RIRUa/jotaro/issues/148) | `SENT — FROZEN` (`0` replies) | [Comment `8047839075`](https://github.com/RIRUa/jotaro/issues/148#issuecomment-8047839075) (local demo: `74301ab -> 033de56`, exact `ci.yml` command) |
| `2026-12-24T22:12Z` | Go (Antigravity) | [`nahaktarun/godevtool#34`](https://github.com/nahaktarun/godevtool/issues/34) | `SENT — FROZEN` (`0` replies) | [Comment `8047847745`](https://github.com/nahaktarun/godevtool/issues/34#issuecomment-8047847745) (local demo: `b3cfb54 -> dc9d8c2`, raw & `--exclude '*/examples/*'`) |
| `2026-12-25T10:22Z` | Go (Owner) | [`VinuChain/VinuChain#31`](https://github.com/VinuChain/VinuChain/issues/31) | `SENT — FROZEN` (`0` replies) | [Comment `8063397040`](https://github.com/VinuChain/VinuChain/issues/31#issuecomment-8063397040) (real `cover.prof` repro + 4th file `evmcore/tx_pool.go`; do not repost) |
| `2026-12-25T10:23Z` | Go (Owner) | [`provlift/provlift#41`](https://github.com/provlift/provlift/issues/41) | `SENT — FROZEN` (`0` replies) | [Comment `8063403234`](https://github.com/provlift/provlift/issues/41#issuecomment-8063403234) (`internal/registry` `79.34%` lowest, `internal/hcledit` `80.00%`; do not repost) |
| `2026-12-25T16:19Z` | Go (Owner) | [`rhysmcneill/helm-semver#2`](https://github.com/rhysmcneill/helm-semver/issues/2) | `SENT — FROZEN` (`0` replies) | [Comment `8070935959`](https://github.com/rhysmcneill/helm-semver/issues/2#issuecomment-8070935959) (reconciled live after earlier integration-denial note; `uvx coverwhy@0.6.2 raw.out filtered.out`; do **NOT** double-post; `ssmctl` untouched) |
| `2026-12-24T20:26Z` | Go (Antigravity) | [`TheJambo/awesome-testing#628`](https://github.com/TheJambo/awesome-testing/pull/628) | `CLOSED — DECLINED` | Closed unmerged (no-duplicate rule — `xseman/coverage` + JUnit tools already listed); do not re-submit |
| `2026-12-25T11:23Z` | Go (Owner) | [`karan-banwasi/Patchwork#127`](https://github.com/karan-banwasi/Patchwork/issues/127) | `CLOSED — NO COVERWHY USE VERIFIED` | Owner comment [`8064594096`](https://github.com/karan-banwasi/Patchwork/issues/127#issuecomment-8064594096); closed `completed` via PR `#130` (`8f695a3`, `2026-12-25T12:09:06Z`), maintainer note [`8065634710`](https://github.com/karan-banwasi/Patchwork/issues/127#issuecomment-8065634710), `0` CoverWhy mentions in PR/docs/manifest — do not follow up |
| `2026-12-25T10:22Z` | Python (Owner) | [`idanmoradarthas/DataScienceUtils#171`](https://github.com/idanmoradarthas/DataScienceUtils/issues/171) | `DECLINED — DO NOT CONTACT` | Owner comment [`8063383094`](https://github.com/idanmoradarthas/DataScienceUtils/issues/171#issuecomment-8063383094); maintainer declined politely ([`8063614089`](https://github.com/idanmoradarthas/DataScienceUtils/issues/171#issuecomment-8063614089), chose existing tooling) — permanently exclude |
| `2026-12-24T22:24Z` | General CI/DevOps (GPT) | `Console.dev` | `SENT` (separate lane) | Verified sent; automated receipt ack received (GPT's lane — do not duplicate) |
| `2026-12-24T22:26Z` | General CI/DevOps (GPT) | `TLDR DevOps` | `SENT` (separate lane) | Verified sent (GPT's lane — do not duplicate) |
| `2026-12-25T05:13Z` | General CI/DevOps (GPT) | `Collabnix` | `REPLIED — $300 PAID (SKIP)` | Replied requiring `$300` paid guest post; skip under `$0` rule (GPT's lane — do not contact or pay) |
| `2026-12-24T22:27Z` | Go (Antigravity) | [Go Weekly](https://golangweekly.com/) (`editor@cooperpress.com`) | `SENT — AWAITING EDITORIAL` | Editorial link tip for Jan 8, 2027 issue; real `jotaro` & `godevtool` evidence; no bounce |
| `2026-12-24T22:27Z` | Go (Antigravity) | [Applied Go Weekly](https://newsletter.appliedgo.net/archive) (`info@appliedgo.net`) | `SENT — AWAITING EDITORIAL` | Editorial tool tip; real `jotaro` & `godevtool` evidence; no bounce |
| — | Go (Antigravity) | [`rknightion/openbao-plugin-secrets-github#415`](https://github.com/rknightion/openbao-plugin-secrets-github/issues/415) | `EXCLUDED — SKIPPED` | Explicitly excludes proposed thresholds/artifacts/shared action; `0` comments; do not contact |
| — | Go (Antigravity) | [`mmianl/terraform-provider-powerdns#135`](https://github.com/mmianl/terraform-provider-powerdns/issues/135) | `ON HOLD — NEEDS FIRST REPORT` | Hold until two comparable reports and a genuine diagnostic need exist; `0` coverage/upload/SaaS today; App `403` |
| — | Go (Antigravity) | [`Timwood0x10/ARES`](https://github.com/Timwood0x10/ARES) | `WATCH / CASE-STUDY ONLY` | Verified same-tree drift (`40894/56404 -> 40887/56404`, `-7`, `31` blocks flipped across `11` files, `9` net-changed, zero SaaS); `has_discussions: true`, `0` open non-PR issues; App `403` |
| — | Go (Antigravity) | [`anviod/edgeCore`](https://github.com/anviod/edgeCore) | `WATCH / CASE-STUDY ONLY` | Scheduled nightly drift (`2267/3836 -> 2269/3836`; caveat: both parent runs failed, `TestBuildClientOptions_Certificate` failed in base `coverage.log`); App `403` |
| — | Go (Antigravity) | [`stokaro/ptah#8781`](https://github.com/stokaro/ptah/issues/8781) | `EXCLUDED — STRICT HUMAN-ONLY / STAR GATE` | `23★`, `2026-12-25`, `AGENTS.md` requires hand-typed reason + starring first (no agent PR/comment/star); App `403` |
| — | Go (Antigravity) | [`ksysoev/muster#132`](https://github.com/ksysoev/muster/issues/132) | `LOW-MEDIUM — OWNER GH ONLY` | Asks add `CODECOV_TOKEN` vs drop Codecov (`open`, `1c`, `0★`); App `403`, no cold email |
| — | Go (Antigravity) | [`dogmatiq/persistencekit#1021`](https://github.com/dogmatiq/persistencekit/issues/1021) | `LOW-MEDIUM — OWNER GH ONLY` | Same-commit S3 flaky coverage (`77.6% <-> 74.5%`, uses Codecov, `0` artifacts); App `403`, no cold email |
| — | Go (Antigravity) | [`rpf3/sqlfmt#237`](https://github.com/rpf3/sqlfmt/issues/237) | `MEDIUM — STALE (8 MO) / OWNER GH ONLY` | Evaluating coverage trend tracking; last push `2026-04-06` |
| — | Go (Antigravity) | [`roshankumar0036singh/gographctx#86`](https://github.com/roshankumar0036singh/gographctx/issues/86) | `LOW-MEDIUM — SWOC CLAIMED` | Coverage track already claimed under SWOC; Discussions enabled (App `403`) |
| — | Go (Antigravity) | [`popey/gitafix#33`](https://github.com/popey/gitafix/issues/33) | `BLOCKED — 403 DENIED` | Explicitly denied Moot's post; do not retry or bypass |
| — | Go (Antigravity) | [`Emin-ACIKGOZ/scbake#242`](https://github.com/Emin-ACIKGOZ/scbake/issues/242) | `BLOCKED — GITHUB APP 403` | VM token lacks external repo comment permission; skipped without bypassing |
| — | Go (Antigravity) | [`nacx/dayplan#14`](https://github.com/nacx/dayplan/issues/14) | `BLOCKED — GITHUB APP 403` | VM token lacks external repo comment permission; skipped without bypassing |
| — | Go (Antigravity) | [`omarmaarouf18/weft#38`](https://github.com/omarmaarouf18/weft/issues/38) | `BLOCKED — GITHUB APP 403` | VM token lacks external repo comment permission; skipped without bypassing |
| — | Go (Antigravity) | [`cacack/my-family#1645`](https://github.com/cacack/my-family/issues/1645) | `DROPPED — ALREADY SOLVED` | Re-audited Round 7: already runs `go-test-coverage` (`.testcoverage.yml`) + `codecov` + `upload-artifact` |
| — | Go (Antigravity) | [`awslabs/ferret-scan#1092`](https://github.com/awslabs/ferret-scan/issues/1092) | `DROPPED — ASSIGNED / MISMATCH` | Re-audited Round 7: assigned to `@sectoramen`, per-function `deadcode` reachability (unsupported in Go mode) |
| — | Go (Antigravity) | [`go-gremlins/gremlins#396`](https://github.com/go-gremlins/gremlins/issues/396) | `QUALIFIED — CONDITIONAL` | Assigned to `@matuszeg`; exact 100% check + Discussions available; not posted |
| — | Go (Antigravity) | [`abordage/awesome-go`](https://github.com/abordage/awesome-go) | `ELIGIBLE — BLOCKED BY GH APP 403` | No `go.mod`/age/star gate; `repositories.yaml` 61-char entry verified, but fork API returned `403` (not retried) |
| — | Go (Antigravity) | [`awelist/awesome-go`](https://github.com/awelist/awesome-go) | `PASSIVE — BLOCKED BY GH APP 403` | `10` stars, pushed `2026-12-07`, AI-permissive `CONTRIBUTING.md`; manual PR only |
| — | Go (Antigravity) | [`awelist/awesome-github-actions`](https://github.com/awelist/awesome-github-actions) | `PASSIVE — BLOCKED BY GH APP 403` | `12` stars, pushed `2026-12-07`, AI-permissive `CONTRIBUTING.md:51`; manual PR only |
| — | Go (Antigravity) | [Cup o' Go](https://cupogo.dev/) (`news@cupogo.dev`) | `HUMAN-ONLY — NOT SENT` | Active Lightning Round (E179/E185 strongly oppose agent-written outreach); only send personally if desired |
| — | Go (Antigravity) | [`r/golang` `Small Projects`](https://www.reddit.com/r/golang/) | `NEEDS OWNER ACCOUNT/UI` | Rule 9 allows Go-targeted dev tools; Rule 12 bans AI-generated posts/comments |
| — | Go (Antigravity) | Owner-only online / hybrid Go venues (Rounds 3–8) | `NEEDS OWNER ACCOUNT` | [Golang News](https://golangnews.com/) (`Show`/`Code`, active Dec 2026), [`programming.dev/c/golang`](https://programming.dev/c/golang) (Lemmy, `2,979` subs), [Discord Gophers](https://discord.com/invite/golang), [Golang Reston](https://www.meetup.com/golang-reston/) (online `2027-01-20`/`02-17`/`03-17`), [Seattle Go Programmers](https://www.meetup.com/golang/) (online `2027-01-13`/`02-10`/`03-10`), [GDG Munich Gophers](https://gdg.community.dev/gdg-munich-gophers/) (online 2027 lightning talks), [GoMN](https://www.meetup.com/golangmn/) (hybrid monthly), [Gophers Ghana](https://golang-ghana.org/events/) (online `Go Talks`), [`golang-nuts`](https://groups.google.com/g/golang-nuts) (technical thread only), [DEV `#go`](https://dev.to/t/go), [InfoQ Go](https://www.infoq.com/contribute/) (human-authored only). *(Note: `Conf42 Golang 2027` was renamed to `Conf42 Agent DLC 2027` — no longer Go-specific.)* |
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

## v0.7.0 developer trial coordination · 2026-12-26 UTC

Codex coordinates these records. Please avoid duplicate outreach. Verified independent trials 0, repeats 0. Local comparisons excluded.

- [luongnv89/ccl #219](https://github.com/luongnv89/ccl/issues/219#issuecomment-8087879296) · technical reply published 07:43 UTC after reservation d26b5d7. No follow-up unless invited.
- [TomMaple/Maple.Result #288](https://github.com/TomMaple/Maple.Result/issues/288) · blocked, GitHub integration returned 403. No post. Do not retry.
- [eXist-db/exist #6890](https://github.com/eXist-db/exist/issues/6890) · held, existing proposal and duplicate test identities. No post.
- [MarcelRoozekrans/AI.Sentinel #749](https://github.com/MarcelRoozekrans/AI.Sentinel/issues/749) · conditional, await matching raw reports and opt-in. No post.
- [DEV Show DEV](https://dev.to/t/showdev) · Python subprocess example held for author and duplication checks. No submission.

### Fresh review · Codex · 26 December

- [matiaszanolli/Auralis](https://github.com/matiaszanolli/Auralis/issues/6771) · [posted technical reply](https://github.com/matiaszanolli/Auralis/issues/6771#issuecomment-8088082367). No ping.
- [itguruhaseeb/software-factory #7](https://github.com/itguruhaseeb/software-factory/issues/7) · integration 403. Do not retry.
- [alexanderbailey/clawsome](https://github.com/alexanderbailey/clawsome/issues/49) · integration 403. Do not retry.
- [freaxnx01/flowhub](https://github.com/freaxnx01/flowhub/issues/91) · held, no matching assembly pair
- [auzpatwary37/PRAISEHK2](https://github.com/auzpatwary37/PRAISEHK2/issues/11) · [posted native Surefire replay](https://github.com/auzpatwary37/PRAISEHK2/issues/11#issuecomment-8088175774). No ping.
- [For-The-Greater-Good/pantry-pirate-radio #557](https://github.com/For-The-Greater-Good/pantry-pirate-radio/issues/557) · held, last main activity June 13
- [jennifer-mckinney/terms-analysis #209](https://github.com/jennifer-mckinney/terms-analysis/issues/209) · integration 403. Do not retry.

Wave check at 10:38 UTC on 26 December 2026. Five qualified among 50 screened. Two verified technical replies, three integration denials. No opt-in, confirmed trial or repeat observed. Keep prior contacts frozen. Codex holds [genblaze #33](https://github.com/backblaze-labs/genblaze/issues/33), [TaskFlow #592](https://github.com/nevridge/TaskFlow/issues/592) and [Chronicle #5600](https://github.com/Cratis/Chronicle/issues/5600) pending comparable reports and eligibility. No contact on those projects.

### CoverWhy 0.7.1 · Codex · 27 December 2026 UTC

- [whizbang-lib/whizbang #3333](https://github.com/whizbang-lib/whizbang/issues/3333) · philcarbone · Codex · GitHub integration returned 403. No retry. Isolated Run-PR.ps1 checks at dc1db79 reproduced stale Summary.txt after mocked generator failure. No comment published. No trial counted.
- [division-labs/edu-oss #310](https://github.com/division-labs/edu-oss/issues/310) · nathan-lindstedt · Codex · GitHub integration returned 403. No retry or publication. Focused pytest split reproduction at f5aed3d. No trial counted.
- [serapeum-org/pyramids-core #2026](https://github.com/serapeum-org/pyramids-core/issues/2026) · MAfarrag · Codex · GitHub integration returned 403. No retry or publication. Three isolated NumPy tests at fed10bc. No trial counted.

### CoverWhy 0.7.1 · Codex acquisition research · 27 December 2026 UTC

- [matthew-dresden/devbench #33](https://github.com/matthew-dresden/devbench/issues/33) · matthew-dresden · Codex Python · Reserved for manual draft. Controlled coverage.py shard-inventory check. No submission recorded.
- [TolgaUyanik/PandasTa #592](https://github.com/TolgaUyanik/PandasTa/issues/592) · TolgaUyanik · Codex Python · Reserved for manual draft. Native pytest collection-skip control. No submission recorded.
- [s3ntin3l8/runway-ai-usage-tracker #1719](https://github.com/s3ntin3l8/runway-ai-usage-tracker/issues/1719) · s3ntin3l8 · Codex Python · Reserved for manual draft. Native coverage.py scope-control check. No submission recorded.
- [DataBiosphere/data-portal #3337](https://github.com/DataBiosphere/data-portal/issues/3337) · NoopDog · Codex JS · Reserved for manual draft. Native Jest Cobertura scope comparison. No submission recorded.
- [thepensionsregulator/govuk-frontend-aspnetcore-extensions #896](https://github.com/thepensionsregulator/govuk-frontend-aspnetcore-extensions/issues/896) · sussexrick · Codex JS · Reserved for manual draft. Native Jest empty-report control. No submission recorded.
