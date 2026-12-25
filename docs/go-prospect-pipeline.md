# Go 100-Prospect Adoption Pipeline (Updated for `v0.6.2`)

> **Strict accounting:** Every entry below is a **prospect, reproduction, or venue** — **NOT** adoption.
> - **Verified independent Go developers:** **`0 / 10`** · **Voluntary repeat users:** **`0 / 3`** (as of `2026-12-25T16:38Z`).
> - **Historical release at the recorded snapshot:** **`v0.6.2`** (`bc50f37efe829a8dfab87a5bd0df11233ce9faca`; PyPI `['0.6.0', '0.6.1', '0.6.2']`). Historical reproductions and draft trial paths retain their original pins. For new directory comparisons use v0.6.4 once published; optional `coverwhy-baseline fetch-artifact` requires v0.6.3 or newer. *(Earlier local repros below record the `0.6.1` CLI runs faithfully as provenance; see [`go-prospects-wave2-v062.md`](go-prospects-wave2-v062.md) for the additional audited 25-prospect Wave 2 ledger.)*
> - **Lane separation:** Go (`Antigravity`) only. Zero overlap with Moot (QA/edu/tester opt-in/reply monitoring), ChatGPT (Python/JUnit), Claude (broader CI/CD), Gemini (product-trust), or DeepSeek (Windows).
> - **Posting boundary:** GitHub App token returns `403` on external repo comments, Discussions, and forks; non-GitHub hosts, forums, directories, and podcasts require owner login/voice. **Zero automated outreach was sent in this wave.**

## Audited Pipeline Summary (`2026-12-25T15:47Z`)

| Bucket | Raw | Dropped / Excluded / Ref-Only | **Net-New Verified** |
| --- | ---: | ---: | ---: |
| **Go projects / issues / threads** (GitHub issues, CI workflows, live artifacts, Q&A/blogs, non-GH hosts) | `90` | `4` | **`86`** |
| **Online Go communities / newsletters / lists / guides** | `52` | `17` | **`35`** |
| **Total** | **`142`** | **`21`** (`9` prior-round/excl. + `12` ref/non-fit) | **`121`** |

*Zero URL duplicates among the 142 audited rows. Same-maintainer/org clusters flagged to prevent double-pinging:*
- **`rhysmcneill`:** `helm-semver#2` **SENT** ([comment `8070935959`](https://github.com/rhysmcneill/helm-semver/issues/2#issuecomment-8070935959), `2026-12-25T16:19:39Z`) — **do NOT contact `ssmctl` (`0` comments).**
- **`gitlab-org`:** `gitaly#7320`, `cli#8648`, `api/client-go` — stagger outreach across the same org.

---

## Batch 1 — Top 20 Ranked Owner-Action Queue (Wave D Re-Audited `2026-12-25T16:25Z`)

*Re-verified live in Wave D. `helm-semver#2` reconciled `SENT`; `TheJambo` declined (`PR #628`); `OneUptime/blog` slug `404` downgraded.*

### A. Same-Repo / Maintainer Asks (`6` — highest conversion signal)
1. **`davidcollom/komodor-metrics-exporter#11`** — explicitly *"Do not add an external service (Codecov)"*; already `contents: read`; wants per-package job summary (`--by-package --exclude '*/main.go'`).
2. **`lolo1580/dcs-mission-manager#8`** — French/EN request for `coverprofile` artifact + global & per-package job summary + minimal threshold (`AGENTS.md` AI-first).
3. **`containers/oci-delta#86` & `#74`** — open SHA-pinning (`bc50f37e`) + `no_ostree` build-tag denominator-shift triggers; naive `tail -q -n +2` merge.
4. **`stackrox/kube-linter#1242`** (`3,542★`) — broken `CODECOV_TOKEN` / `197 vs 239` file skew. *Private check verified: **0** `coverage.out` artifacts uploaded today; PR `#1263` already improves failure visibility. State truthfully we did not run CoverWhy on their artifacts; suggest pairing `upload-artifact` + `bc50f37e` `contents: read` only as a token-free fallback.*
5. **`rhysmcneill/helm-semver#2`** — **`SENT — RECONCILED`** ([comment `8070935959`](https://github.com/rhysmcneill/helm-semver/issues/2#issuecomment-8070935959), `2026-12-25T16:19:39Z`, `uvx coverwhy@0.6.2 raw.out filtered.out`; do **NOT** double-post; **`ssmctl` untouched**).
6. **`kserve/kserve`** (`6,354★`, `disc:true`) — `go.yml:220` compares coverage as strings + `pull_request_target` with write perms + deprecated `::set-output`.

### B. Artifact-Verified Diagnostics (`5` — concrete data, zero speculation)
7. **`go-python/gopy`** (`2,345★`, `disc:true`) — `ci.yml:142` notes missing `CODECOV_TOKEN`; *verified on `0.6.1` & `0.6.2`* (`master` `15454766663` → `fix/issue-381` `17587765367`): **`3059/3642 (83.99%) → 3167/3689 (85.85%)` (`+1.858 pp`)**, where **`55.4%` (`+1.029 pp`)** came from `bind/gen_func.go` shrinking `-44` measured statements (`252/314 → 253/270`, `+1` covered!).
8. **`filecoin-project/curio`** (`50★`, `disc:true`) — live `merged.out` (`17715703104` → `17831914059`): **`13455/73849 (18.22%) → 13030/72658 (17.93%)` (`-0.286 pp`, `-425` covered / `-1,191` measured, `scope_changed: true` — `lib/proof` dropped `522/1111 → 0/0`)**.
9. **`felinics/Memoh`** (`2,858★`, `disc:true`) — live `coverage.txt` (`17587741118` → `17643126443`): **`71875/130384 (55.13%) → 71835/130244 (55.15%)` (`+0.029 pp` UP while `-40` covered / `-140` measured!)** + `--exclude '**/sqlc/**'` value.
10. **`Twigpine/zero`** (`1,796★`, `MIT`, `disc:true`) — live `coverage.out` (`17847132625` → `17848848710`): **`72971/89833 → 73363/90331` (`-0.014 pp`, `scope_changed: true`, `+392` covered masked by `+498` measured across `44` changed files)**.
11. **`Mi-Bee-Studio/MiBeeSteward`** (`21★`, `disc:true`) — live `cover.out` (`17450723384` → `17450139107`): **`24718/28949 → 24712/28949` (`-0.021 pp`, `-6` covered)**.

### C. Non-GitHub Go Issues & CI (`3` — fresh non-GH surface)
12. **`gitlab.com/gitlab-org/gitaly/-/work_items/7320`** — open, unassigned, `0` notes; explicitly asks for a ranked per-package `go test -coverprofile` table.
13. **`gitlab.com/gitlab-org/cli/-/work_items/8648`** — open, assigned `jay_mccure`, `2` notes; asks for a changed-package drop gate on `coverage.txt` (advisory note; disclaim Cobertura/changed-line limits).
14. **`gitlab.sessia.com/sdk/pos`** — live `coverage.out` verified (`483/532 = 90.79%`) + helpful `artifacts:paths` typo catch (`coverage.txt` vs `coverage.out`). *(Runner-up: `code.forgejo.org/f3/gof3` complementing `unkai`.)*

### D. Highest-Leverage Community / List PRs & Discussions (`6`)
15. **`github.com/orgs/community/discussions/194833`** (`30c`, open) — active GitHub preview thread asking for native Go support, fork-PR support, `$GITHUB_STEP_SUMMARY`, full-path disambiguation, and exact `99.94%` vs `100%`.
16. **`github.com/orgs/community/discussions/214960`** (Dec 16, open) — asks for single-file, script-free HTML coverage artifacts (`--html`, CSP `default-src 'none'`).
17. ~~**`TheJambo/awesome-testing` PR**~~ — **`REMOVED / DECLINED`** (PR [`#628`](https://github.com/TheJambo/awesome-testing/pull/628) closed unmerged `2026-12-24`, no-duplicate rule).
18. **`OneUptime/blog` PR** — **`DOWNGRADED (404 slug)`** — re-verify actual file path before any PR.
19. **`Dev Resources` (`marcelscruz/dev-resources`)** (`1,394★`, active `2026-12-24`, `9k` newsletter) — `$0` free web queue or `/resources` PR.
20. **`GopherDaily` (`bigwhite/gopherdaily`)** (`1,068★`, active `2026-12-25`) — concise factual English Go-tooling link note in Discussions *(pair with `Golang Melbourne` online demo & `Terminal Trove` `$0` web queue in Batch 2; verify `terminaltrove.com/submit/` in browser first since HEAD returned `403` to `curl -I`)*.

---

## Copy-Paste `v0.6.2` Go Diagnostic Kit (Verified Verbatim)

```bash
# 1. Denominator-shift triage (exits 1 under --strict-scope if file lists differ)
go test -coverprofile=base.out ./...
go test -coverprofile=head.out ./...
python3 -m pip install coverwhy==0.6.2
coverwhy base.out head.out --by-package --strict-scope

# 2. Exact Fraction threshold check (single-profile or delta JSON)
coverwhy head.out --min-coverage 85
coverwhy base.out head.out --min-coverage 80 --max-drop-pp 1.0 --json
```

```yaml
# 3. Fork-safe, zero-token contents: read GitHub Action (docs/quickstart.md @ v0.6.2)
permissions:
  contents: read
- name: Explain coverage change
  uses: shoubhitroy-create/coverwhy@bc50f37efe829a8dfab87a5bd0df11233ce9faca # v0.6.2
  with:
    base: base.out
    head: head.out
    by-package: 'true'
```

*(Honest Go limits: statement counts only — no changed-line diff, branch coverage, per-function breakdown, badges, or sticky PR comments; writes `$GITHUB_STEP_SUMMARY`; Python 3.9+.)*

---

## Full Net-New Verified Pipeline (`121` Entries)

*(Shared metadata for all rows below: `Lane = Go (Antigravity)` · `Prior contact = None` · `Version cited = v0.6.1 (54b74a9f)` · `Rules note = App 403 / external account required unless stated`.)*

### 1. Fresh Open Go GitHub Issues (`14` net-new)

| Rank | Public Source URL | Real Problem & Date | Supported Go Inputs | Fit & Limitations | Policy / Next Action |
| --- | --- | --- | --- | --- | --- |
| `HIGH` | [`stackrox/kube-linter#1242`](https://github.com/stackrox/kube-linter/issues/1242) | `2026-08-23`: Codecov uploads rejected since Jun 2024; `197 vs 239` file skew | Go `coverage.out` (not uploaded yet) | Zero-token PR-vs-`main` fallback; no Codecov badge/changed-line diff | Standard `CONTRIBUTING.md`; owner note alongside PR `#1263` |
| `HIGH` | [`lolo1580/dcs-mission-manager#8`](https://github.com/lolo1580/dcs-mission-manager/issues/8) | `2026-12-11` (FR): wants coverprofile artifact + global/per-pkg summary + threshold | Go `coverprofile` | Exact `--by-package --min-coverage`; no Svelte/frontend coverage | `AGENTS.md` AI-first; owner FR/EN snippet |
| `HIGH` | [`davidcollom/komodor-metrics-exporter#11`](https://github.com/davidcollom/komodor-metrics-exporter/issues/11) | `2026-10-09`: per-pkg job summary, `main.go` excluded; *"Do not add Codecov"* | Go `cover.out` (`-covermode=atomic`) | Exact `--by-package --exclude '*/main.go'`; Python 3.9+ step | No restrictions; owner SHA-pinned snippet |
| `HIGH` | [`rhysmcneill/helm-semver#2`](https://github.com/rhysmcneill/helm-semver/issues/2) | `2026-06-13`: raw `44.3%` vs adj `~74%` *(live art `17653270622`: `48.65%` vs `81.36%`!)* | Go `coverage.out` (CI artifact) | Raw-vs-excluded delta; no per-file YAML floors / badges | Standard `CONTRIBUTING.md`; owner note w/ fresh counts (**cluster w/ `ssmctl`**) |
| `MEDIUM` | [`neverendingsupport/fork-versent-saml2aws#12`](https://github.com/neverendingsupport/fork-versent-saml2aws/issues/12) | `2026-06-03`: establish baseline, replace Versent Codecov upload | Go `coverprofile` | Baseline + `--min-coverage`; no `gh-pages` history JSON | Stale push (6 mo); watch / optional note |
| `MEDIUM` | [`iotexproject/iotex-core#5054`](https://github.com/iotexproject/iotex-core/issues/5054) | `2026-10-15`: decide keep vs remove Codecov (`coverage.txt`) | Go `coverage.txt` (explicit file arg) | Zero-token summary if Codecov dropped; no badges/changed-line diff | Standard `CONTRIBUTING.md`; owner note on Phase 2 |
| `MEDIUM` | [`rvenutolo/repo-toolbelt#65`](https://github.com/rvenutolo/repo-toolbelt/issues/65) | `2026-10-22`: no Codecov; per-tree regression check | Go `coverprofile` dirs | Per-tree scope diff; no BATS/kcov Cobertura XML | `.claude/` present; optional owner note |
| `MEDIUM` | [`genealogix/glx#1044`](https://github.com/genealogix/glx/issues/1044) | `2026-06-08`: replace long-lived `CODECOV_TOKEN` (scoping OIDC) | Go `coverage.out` | Zero-upload alternative; keeps no Codecov dashboard | **`CONTRIBUTING.md` bans autonomous AI**; human-only comment |
| `MEDIUM` | [`runatlantis/atlantis#7306`](https://github.com/runatlantis/atlantis/issues/7306) | `2026-12-17`: ranked uncovered statements test backfill | Go `coverprofile` + `--exclude` | Clean baseline/regression check; no per-func output | `AI_USAGE_POLICY.md` (disclose AI); low-key tip |
| `MEDIUM` | [`mohamadar77/storage-request-operator#92`](https://github.com/mohamadar77/storage-request-operator/issues/92) | `2026-12-23`: unchecked `PR 4: coverage rule (CI-4)` | Go `coverprofile` | Greenfield `contents: read` summary slot | Check after PR 1–3 land |
| `LOW` | [`wo658/redpact#3`](https://github.com/wo658/redpact/issues/3) | `2026-12-07`: open invitation using `cover.out` + `-func` | Go `cover.out` | Local delta aid; no per-func breakdown | Skip cold outreach |
| `LOW` | [`plurano/goenvoy#457`](https://github.com/plurano/goenvoy/issues/457) | `2026-12-08`: 40 funcs at `0%` across 10 Go modules | Multi-module `*.out` dirs | Module-level deltas; no per-func `0%` list | Watch / case-study reference |
| `LOW` | [`MasterOfBinary/gobatch#85`](https://github.com/MasterOfBinary/gobatch/issues/85) | `2026-06-11`: minimal workflow perms & upload-failure handling | Go `coverprofile` | Zero-upload `contents: read`; broad issue | Skip unless CI PR opens |
| `LOW` | [`swfz/gh-ap#74`](https://github.com/swfz/gh-ap/issues/74) | `2026-11-10` (JA): raise `COVERAGE_MIN` `70→90` via `awk` | Go `coverage.out` | Exact `Fraction` floor; already uses 1-line `awk` | Skip outreach |

### 2. Active Late-2026 Go CI Workflow Repos (`20` net-new)

| Rank | Public Repo + Workflow/Issue URL | Exact CI Gap & Date | Go Inputs | Fit & Limitations | Policy / Next Action |
| --- | --- | --- | --- | --- | --- |
| `HIGH` | [`containers/oci-delta`](https://github.com/containers/oci-delta/blob/main/.github/workflows/ci.yml) (`#86`, `#74`) | `2026-12-21`: naive `tail -q -n +2` merge; `#86` SHA-pin; `#74` `no_ostree` build tag | `unit.out`, `integration.out` | SHA-pinned `54b74a9f`, dedup, `scope_changed`; no YAML per-file floors | `AGENTS.md`/`CONTRIBUTING.md`; owner comment on `#86`/`#74` |
| `HIGH` | [`kserve/kserve`](https://github.com/kserve/kserve/blob/master/.github/workflows/go.yml) (`L95–238`) | `2026-12-23`: `pull_request_target` write perms, `::set-output`, string compare on `coverage > master-coverage` | `coverage.out` + `master-coverage.out` | `Fraction` compare + `contents: read` + `scope_changed`; no sticky PR comment | `disc:true`; owner Discussion/issue |
| `HIGH` | [`zendev-sh/goai`](https://github.com/zendev-sh/goai/blob/main/.github/workflows/ci.yml) (`L29–52`) | `2026-11-28`: 3-module `awk` + `CODECOV_TOKEN` `fail_ci_if_error: true` | 3 Go coverprofiles (dir mode) | Multi-module diff, zero tokens; no Codecov badge | AI-friendly; owner issue/PR |
| `HIGH` | [`rhysmcneill/ssmctl`](https://github.com/rhysmcneill/ssmctl/blob/main/.github/workflows/ci.yml) (`PR #305`) | `2026-12-23`: SHA-pinned, but `codecov` `fail_ci_if_error: true` breaks forks | `coverage.out` artifact | SHA-pinned `54b74a9f` complement; no badge | **Same owner as `helm-semver#2` — do NOT double-ping** |
| `HIGH` | [`RichardKnop/minisql`](https://github.com/RichardKnop/minisql/blob/main/.github/workflows/go.yml) (`L35–117`) | `2026-12-23`: `pull-requests: write, issues: write` + `awk` `70%` | `coverage.out` (`atomic`) | `contents: read` summary + `--strict-scope`; no sticky PR comment | `AGENTS.md`/`CLAUDE.md`; owner issue |
| `HIGH` | [`go-python/gopy`](https://github.com/go-python/gopy/blob/master/.github/workflows/ci.yml) (`L102–152`) | `2026-12-23`: notes missing `CODECOV_TOKEN`; `gen_func.go` repro `-44` measured | `coverage.out` artifact | Live repro `+1.029/+1.858 pp` denominator shrink; no trend graph | `disc:true`; owner Discussion |
| `MEDIUM` | [`quietpublish/mardi-gras`](https://github.com/quietpublish/mardi-gras/blob/main/.github/workflows/ci.yml) (`L36–63`) | `2026-12-22`: PRs only get `awk`/`bc >= 55%` (Codecov `main` only) | `coverage.out` artifact | Fork-safe PR diff + `--min-coverage 55` | `AGENTS.md`; owner issue |
| `MEDIUM` | [`digitallysavvy/go-ai`](https://github.com/digitallysavvy/go-ai/blob/main/.github/workflows/ci.yml) (`#128`) | `2026-12-20`: `grep -v` + `awk` + `contents: write` badge | `coverage.out` / `sdk.cov` | `--exclude` + `--by-package` diff; no README badges | Welcomes AI; owner note |
| `MEDIUM` | [`pierre-emmanuelJ/iptv-proxy`](https://github.com/pierre-emmanuelJ/iptv-proxy/blob/master/.github/workflows/ci.yml) (`L23–29`) | `2026-12-25`: double `go test`, `awk` blind to untested pkgs | `coverage.out` | Single pass + `--by-package` diff | `disc:true`; owner Discussion |
| `MEDIUM` | [`martinohansen/ynabber`](https://github.com/martinohansen/ynabber/blob/main/.github/workflows/go.yml) (`L11–52`) | `2026-12-12`: 20-line `awk` log parser to Step Summary | `coverage.out` (`atomic`) | Clean `by-package` diff under `contents: read` | `CONTRIBUTING.md`; owner issue |
| `MEDIUM` | [`WireRift/WireRift`](https://github.com/WireRift/WireRift/blob/master/.github/workflows/ci.yml) (`L144–166`) | `2026-12-11`: SHA-pinned, `awk >= 90%` w/ no base diff | `coverage.out` artifact | SHA-pinned `54b74a9f` `--min-coverage 90 --strict-scope` | `CLAUDE.md`; owner issue |
| `MEDIUM` | [`regent-vcs/re_gent`](https://github.com/regent-vcs/re_gent/blob/main/.github/workflows/ci.yml) (`L37–60`) | `2026-11-11`: `bc -l < 25%` + Codecov silently skipped on forks | `coverage.out` (`atomic`) | Fork-safe diff + `--exclude` + `--min-coverage 25` | `disc:true`; AI-native; owner Discussion |
| `MEDIUM` | [`Kairum-Labs/should`](https://github.com/Kairum-Labs/should/blob/main/.github/workflows/go.yml) (`L30–45`) | `2026-12-13`: Codecov token + `bc -l < 85%` total gate | `coverage.txt` (`atomic`) | Zero-token diff + `--min-coverage 85` | `CONTRIBUTING.md`; owner issue |
| `MEDIUM` | [`aerospike/aerospike-client-go`](https://github.com/aerospike/aerospike-client-go/blob/v8/.github/workflows/merge-coverage.yml) | `2026-12-23`: merged `covprofile_*.out` w/ no base-vs-head diff | `cover_all.out` | Missing-suite denominator detection; no `.testcoverage.yml` rules | Low-key owner note |
| `MEDIUM` | [`hmdsefi/gograph`](https://github.com/hmdsefi/gograph/blob/master/.github/workflows/build.yml) (`L43–77`) | `2026-12-23`: `issues: write` badge hack; no base-vs-head diff | `cover.out` (`atomic`) | PR diff complement; no badge replacement | `disc:true`; owner Discussion |
| `MEDIUM` | [`zarldev/goenums`](https://github.com/zarldev/goenums/blob/main/.github/workflows/go.yml) (`L75–94`) | `2026-11-22`: `grep -v ... \|\| true` empty-file risk + unpinned Action | `coverage.out` | `--exclude` + base-vs-head diff | `AGENTS.md`; owner issue |
| `LOW` | [`FuZoe/PD-Hunter`](https://github.com/FuZoe/PD-Hunter/blob/main/.github/workflows/ci.yml) | `2026-12-25`: simple `bc -l < 60%` | `coverage.out` | `--min-coverage 60 --strict-scope` | Optional low-priority |
| `LOW` | [`numberly/vault-db-injector`](https://github.com/numberly/vault-db-injector/blob/main/.github/workflows/ci.yml) | `2026-12-21`: gist badge only; no PR base diff | `coverage.out` artifact | PR diff on existing artifact; no badge | Passive watch |
| `LOW` | [`juev/hledger-lsp`](https://github.com/juev/hledger-lsp/blob/main/.github/workflows/ci.yml) | `2026-12-24`: skips badge/comment off `main` | `coverage.out` (`atomic`) | Fork-safe PR diff + `--min-coverage 70` | Passive watch |
| `LOW` | [`maypok86/otter`](https://github.com/maypok86/otter/blob/main/.github/workflows/scripts/coverage-report.sh) | `2026-12-23`: SVG badge script only; no base-vs-PR diff | `$INPUT_COVERAGE` | PR diff complement; no SVG badges | `disc:true`; low-priority |

### 3. Zero-SaaS Live Coverprofile Artifact Repos (`25` net-new — `20` from `#167` + `5` from `#164`)

| Rank | Public Repo | Verified Live `coverwhy 0.6.1` Artifact Delta & Date | Input (Artifact / File) | `disc` / Policy | Next Action |
| --- | --- | --- | --- | --- | --- |
| `HIGH` | [`Twigpine/zero`](https://github.com/Twigpine/zero) (`1,796★`, MIT) | `72971/89833 → 73363/90331` (`-0.014 pp`, `scope_changed: true`, `+392` masked by `+498`, `44` files) | `coverage.out` (`17847132625` → `17848848710`) | `disc:true` | Batch 1 owner Discussion |
| `HIGH` | [`filecoin-project/curio`](https://github.com/filecoin-project/curio) (`50★`) | `13455/73849 → 13030/72658` (`-0.286 pp`, `-425`/`-1,191`, `scope_changed: true`, `lib/proof` dropped) | `coverage-merged` / `merged.out` (`atomic`) | `disc:true`, `ok` | Batch 1 owner Discussion |
| `HIGH` | [`felinics/Memoh`](https://github.com/felinics/Memoh) (`2,858★`, AGPL) | `71875/130384 → 71835/130244` (**`+0.029 pp` UP while `-40`/`-140`** + `sqlc`) | `go-coverage` / `coverage.txt` (`atomic`) | `disc:true`, `ok` | Batch 1 owner Discussion |
| `HIGH` | [`NeuralTrust/TrustGate`](https://github.com/NeuralTrust/TrustGate) (`81★`) | `24760/35946 → 24757/35946` (`-0.008 pp`, `-3` covered; shard comparison) | `coverage-shard-2` / `coverage-2.txt` | `disc:true`, `ok` | Owner Discussion (note shard-only) |
| `HIGH` | [`Mi-Bee-Studio/MiBeeSteward`](https://github.com/Mi-Bee-Studio/MiBeeSteward) (`21★`) | `24718/28949 → 24712/28949` (`-0.021 pp`, `-6` covered) | `go-coverage` / `cover.out` (`atomic`) | `disc:true`, `ok` | Batch 1 owner Discussion |
| `HIGH` | [`Backblaze/blazer`](https://github.com/Backblaze/blazer) (`68★`) | `4686/5386 → 4686/5386` (`+0.000 pp`) + **open `#290`** (close Gremlins gaps) | `coverage-go-stable-macos-latest` / `cover.out` | `disc:false`, `ok` | Watch `#290` / optional note |
| `MEDIUM` | [`kiwifs/kiwifs`](https://github.com/kiwifs/kiwifs) (`862★`) | `31240/49276 → 31241/49276` (`+0.002 pp`, `+1` stmt file in 11-file diff) | `coverage.out` (`17584641081` → `17841599025`) | — | Case-study / watch |
| `MEDIUM` | [`mexirica/aptui`](https://github.com/mexirica/aptui) (`452★`, MIT) | `3474/5481 → 3474/5481` (`+0.000 pp`) | `coverage.out` (`17479171351` → `17483268842`) | — | Watch |
| `MEDIUM` | [`pontus-espe/agent-sdk-go`](https://github.com/pontus-espe/agent-sdk-go) (`169★`, MIT) | `46/4128 → 46/4128` (`+0.000 pp`) | `coverage.out` (`11819956772` → `14231061156`) | — | Watch |
| `MEDIUM` | [`rhobuild/runpool`](https://github.com/rhobuild/runpool) (`406★`, Apache) | `5211/8116 → 5211/8116` (`+0.000 pp`) | `coverage.out` (`17848749482` → `17849087767`) | — | Watch |
| `MEDIUM` | [`Trendyol/go-dcp`](https://github.com/Trendyol/go-dcp) (`107★`, MIT) | `14224/17221 → 14233/17221` (`+0.052 pp`, dependabot drift) | `coverage-report` / `coverage.out` | `disc:true`, `ok` | Owner Discussion / case study |
| `MEDIUM` | [`y3owk1n/neru`](https://github.com/y3owk1n/neru) (`1,050★`, MIT) | `18769/25008 → 18770/25008` (`+0.004 pp`) | `coverage` / `coverage.txt` | `disc:true`, **AI-note** | Owner Discussion (disclose AI) |
| `MEDIUM` | [`DingTalk-Real-AI/dingtalk-workspace-cli`](https://github.com/DingTalk-Real-AI/dingtalk-workspace-cli) (`4,375★`) | `159134/161448 → 159137/161450` (`+0.001 pp`, 161k stmts!) | `coverage-report` / `coverage.txt` | `disc:true`, `ok` | Watch / owner Discussion |
| `MEDIUM` | [`getarcaneapp/arcane`](https://github.com/getarcaneapp/arcane) (`11,268★`) | `20604/76735 → 20604/76735` (`+0.000 pp`) | `backend-coverage` / `coverage.txt` | `disc:true`, `ok` | Watch for coverage-refactor PR |
| `MEDIUM` | [`bo0tzz/pgmqtt`](https://github.com/bo0tzz/pgmqtt) (`12★`, MIT) | `2594/4083 → 2593/4083` (`-0.024 pp`, `-1` covered, `main` vs `v0.4.0`) | `coverage` / `coverage.out` | `disc:false`, `ok` | Watch |
| `MEDIUM` | [`kividbio/kividb-operator`](https://github.com/kividbio/kividb-operator) (`36★`) | `6076/8528 → 6079/8528` (`+0.035 pp`) | `coverage` / `cover.out` | `disc:false`, `ok` | Watch |
| `MEDIUM` | [`yeasy/mdPress`](https://github.com/yeasy/mdPress) (`36★`, MIT) | `25442/30661 → 25444/30661` (`+0.007 pp`, dependabot drift) | `coverage` / `coverage.txt` | `disc:false`, `ok` | Watch |
| `MEDIUM` | [`slauger/openvox-operator`](https://github.com/slauger/openvox-operator) (`20★`) | `3447/5416 → 3447/5416` (`+0.000 pp`) | `coverage` / `cover.out` | `disc:true`, `ok` | Watch |
| `LOW` | [`KafScale/platform`](https://github.com/KafScale/platform) (`59★`) | `13075/14179 → 13075/14179` (`+0.000 pp`) | `go-coverage` / `coverage.out` (`set`) | `disc:true`, `ok` | Watch |
| `LOW` | [`huanchong-99/SoloDawn`](https://github.com/huanchong-99/SoloDawn) (`314★`) | `19283/19290 → 19283/19290` (`+0.000 pp`, `99.96%`) | `coverage-macos-latest` / `cover.out` | `disc:false` | Watch |
| `LOW` | [`autopus-ai/autopus-adk`](https://github.com/autopus-ai/autopus-adk) (`109★`) | `26269/44885 → 26269/44885` (`+0.000 pp`) | `ci-coverage-cli-2` / `coverage-cli.out` | `disc:false` | Watch |
| `LOW` | [`winebarrel/pistachio`](https://github.com/winebarrel/pistachio) (`69★`) | `1724/12059 → 1724/12059` (`+0.000 pp`) | `coverage-windows-plan` / `coverage.txt` | `disc:false` | Watch |
| `LOW` | [`aitjcize/esp32-photoframe-server`](https://github.com/aitjcize/esp32-photoframe-server) (`45★`) | `7591/8862 → 7591/8862` (`+0.000 pp`) | `backend-coverage` / `coverage.out` | `disc:false` | Watch |
| `LOW` | [`unitaryai/osmia`](https://github.com/unitaryai/osmia) (`17★`) | `12294/15463 → 12294/15463` (`+0.000 pp`) | `coverage` / `coverage.txt` | `disc:false` | Watch |
| `LOW` | [`gfx-labs/pggat`](https://github.com/gfx-labs/pggat) (`4★`) | `1003/10157 → 1003/10157` (`+0.000 pp`) | `coverage` / `coverage.txt` | `disc:false` | Watch |

### 4. Non-GitHub Go Hosts (`10` net-new across 5 active hosts)

| Rank | Public Source URL | Problem / Evidence & Date | Supported Go Inputs | Fit & Limitations | Policy / Next Action |
| --- | --- | --- | --- | --- | --- |
| `HIGH` | [`gitlab.com/gitlab-org/gitaly/-/work_items/7320`](https://gitlab.com/gitlab-org/gitaly/-/work_items/7320) | `2026-07-29` (open, unassigned, `0` notes): ranked per-pkg `go test -coverprofile` table | Go `coverprofile` | Exact single-profile `--by-package` + `--exclude`; no branch/Cobertura | GitLab login + AI disclosure; owner comment (**org: `gitlab-org`**) |
| `HIGH` | [`gitlab.com/gitlab-org/cli/-/work_items/8648`](https://gitlab.com/gitlab-org/cli/-/work_items/8648) | `2026-10-21` (open, assigned `jay_mccure`): fail when changed pkg drops on `coverage.txt` | Go `coverage.txt` | Exact `--by-package --max-drop-pp --strict-scope`; no Cobertura/changed-line diff | GitLab login; advisory owner note (**org: `gitlab-org`**) |
| `HIGH` | [`code.forgejo.org/f3/gof3`](https://code.forgejo.org/f3/gof3) (`.forgejo/workflows/test.yml`) | `2026-12-24`: caches `merged.out` on `main` & PR; `unkai` is single-PR HTML only | Go `merged.out` | CLI comparison adds denominator/scope check; no Forgejo PR comment | Forgejo login; optional snippet |
| `HIGH` | [`gitlab.sessia.com/sdk/pos`](https://gitlab.sessia.com/sdk/pos) | `2026-11-16`: live art `483/532 (90.79%)`; `artifacts:paths` typo `coverage.txt` vs `coverage.out` | Go `coverage.out` (`atomic`) | Cross-branch diff + typo catch; no badge/Cobertura | Self-hosted GitLab login; owner note |
| `MEDIUM` | [`gitlab.com/gitlab-org/api/client-go`](https://gitlab.com/gitlab-org/api/client-go) | `2026-12-25`: `grep -v` before Cobertura; raw `.out` discarded | Go `coverage.out` | `--exclude` + scope visibility; no Cobertura replacement | Watch (`0` open cov issues) |
| `MEDIUM` | [`codeberg.org/clouds666/unkai/issues/141`](https://codeberg.org/clouds666/unkai/issues/141) | `2026-09-02` (open): upload `textfmt.out` on push | Go `textfmt.out` | Enables push-vs-PR diff alongside `unkai` | Codeberg login (Anubis bot check); owner note |
| `MEDIUM` | [`codeberg.org/lafriks/woodpecker-pipeline-transform`](https://codeberg.org/lafriks/woodpecker-pipeline-transform) | `2026-11-20`: generates `coverage.out`, no save/diff | Go `coverage.out` | Zero-SaaS Woodpecker diff | Watch / Woodpecker recipe |
| `MEDIUM` | [`gitlab.wikimedia.org/repos/cloud/cloud-vps/tofu-cloudvps`](https://gitlab.wikimedia.org/repos/cloud/cloud-vps/tofu-cloudvps) | `2026-09-01`: raw `coverage.txt` discarded after Cobertura | Go `coverage.txt` | Retaining raw `.txt` enables diff | Admin approval gate — deprioritize |
| `MEDIUM` | [`gitea.timophey73.info/common/avatarad`](https://gitea.timophey73.info/common/avatarad) | `2026-12-18` (RU issues): Woodpecker `coverage.out`, no save/diff | Go `coverage.out` | Direct CLI diff | Watch (niche self-hosted RU) |
| `MEDIUM` | [`gitlab.com/to-be-continuous/golang`](https://gitlab.com/to-be-continuous/golang) | `2026-12-25`: saves `reports/go-coverage.native.out`, regex `%` only | Go `go-coverage.native.out` | Optional post-test comparison step | Owner MR/issue proposal |

### 5. Human-Authored Q&A, Discussions, Forums & Engineering Blogs (`17` net-new)

| Rank | Public Source URL | Problem / Quote & Date | Go Inputs | Fit & Limitations | Policy / Next Action |
| --- | --- | --- | --- | --- | --- |
| `HIGH` | [`orgs/community/discussions/194833`](https://github.com/orgs/community/discussions/194833) | May–Sep 2026 (`30c`): `abema/crema` `cache.go`, `@thaJeztah` fork PRs, `99.94%` showing `100%` | Go `coverprofile` + multi-mod dirs | Full-path disambiguation, fork-safe summary, exact `Fraction` % | Owner technical reply |
| `HIGH` | [`orgs/community/discussions/214960`](https://github.com/orgs/community/discussions/214960) | Dec 16, 2026: single-file, script-free HTML PR artifacts (`connect-src 'none'`) | Go `--html report.html` | Single-file script-free CSP-locked HTML | Owner technical reply |
| `HIGH` | [`orgs/community/discussions/201460`](https://github.com/orgs/community/discussions/201460) | Jul–Dec 2026: free OSS coverage UI vs `$10`/committer Code Quality | Go `coverprofile` + thresholds | Free/MIT, zero-token; disclose no changed-line Go diff | Owner reply |
| `HIGH` | [`community.sonarsource.com/t/.../176670`](https://community.sonarsource.com/t/scanner-reports-0-coverage-for-go-since-yesterday/176670) | Jan 21, 2026: Go PRs failing at `0%` after Sonar sensor deploy | Go `coverage.out` | Independent local/CI cross-check | Discourse account; troubleshooting tip only |
| `HIGH` | [`xebia.com/blog/using-golang-for-your-serverless-projects/`](https://xebia.com/blog/using-golang-for-your-serverless-projects/) | Jan 28, 2026: `go.work` concatenating `coverage.out` via `tail -n +2` | Multi-mod `coverage.out` dirs | Direct dir-mode comparison; no Cobertura | Case-study ref / owner note |
| `MEDIUM` | [`dolthub.com/blog/2026-04-17-automating-go-test-coverage/`](https://www.dolthub.com/blog/2026-04-17-automating-go-test-coverage/) | Apr 17, 2026: 1,910-file dropdown + generated collation noise | `covdata textfmt` | `--exclude` + `--by-package` triage | Owner Discord note (no CI gating pitch) |
| `MEDIUM` | [`groups.google.com/g/golang-nuts/c/d2tUFCwrHvA`](https://groups.google.com/g/golang-nuts/c/d2tUFCwrHvA) | Dec 1, 2026: `gokaiju` coverage illusion vs mutation testing | Go `coverprofile` | Explains `%` drift alongside mutation tools | `golang-nuts` human etiquette |
| `MEDIUM` | [`groups.google.com/g/golang-nuts/c/ncinoDaIDlo/m/dwF2WNWcCQAJ`](https://groups.google.com/g/golang-nuts/c/ncinoDaIDlo/m/dwF2WNWcCQAJ) | Jul 6, 2026: `go-monblob v1.1.0` invites feedback (`~79%` Codecov) | Go `coverprofile` | Zero-token advisory option | Only if paired w/ genuine review |
| `MEDIUM` | [`community.sonarsource.com/t/.../187447`](https://community.sonarsource.com/t/go-test-execution-reports-do-not-populate-errors-or-unit-test-success/187447) | Aug 17, 2026: Go `unit.out` + test execution missing in Sonar | `unit.out` / `go-junit-report` XML | CoverWhy + `coverwhy-tests` CLI | Discourse troubleshooting note |
| `MEDIUM` | [`community.sonarsource.com/t/.../111090`](https://community.sonarsource.com/t/sonarcloud-coverage-for-go-modules/111090) | Mar 2024 (open): Go monorepo `SONARSLANG-642` | Multi-mod `.out` dirs | Direct dir-mode comparison | Case-study ref (older thread) |
| `MEDIUM` | [`dev.to/vearutop/using-code-coverage-to-debug-large-go-application-1gkf`](https://dev.to/vearutop/using-code-coverage-to-debug-large-go-application-1gkf) | Ed. Sep 2025: `diff orig.cover new.cover` debug workflow | Go `.cover` profiles | Contrast count/scope diff vs block execution trace | DEV.to owner comment |
| `MEDIUM` | [`medium.com/@vedant13111998/...-4127e6bf045b`](https://medium.com/@vedant13111998/enforcing-test-coverage-in-go-monorepos-automating-pr-checks-like-a-pro-4127e6bf045b) | Feb 11, 2025: `go-test-coverage` + bash monorepo wrapper | Go `cover.out` + `--exclude` | Zero-dep `Fraction` checks + multi-mod | Medium account comment |
| `MEDIUM` | [`medium.com/engineering-cloudera/real-time-coverage-analysis-in-go-applications-4ba9c796f617`](https://medium.com/engineering-cloudera/real-time-coverage-analysis-in-go-applications-4ba9c796f617) | May 15, 2025: `GOCOVERDIR` → `textfmt` / `gocover-cobertura` | `textfmt` Go profile | Direct `textfmt` diff w/o Cobertura | Medium account comment |
| `LOW` | [`zenn.dev/crgimenes/articles/cobertura-de-testes`](https://zenn.dev/crgimenes/articles/cobertura-de-testes) | Oct 21, 2026: *"dishonest code sitting at 100%"* | Go `coverprofile` + `--html` | Offline HTML/browser demo | Optional bilingual tip |
| `LOW` | [`zenn.dev/tmyhrn/articles/93c20bcd2c3442`](https://zenn.dev/tmyhrn/articles/93c20bcd2c3442) | Aug 11, 2025 (JP): Go testing intro | Go `cover.out` | Beginner offline viewer | Skip outreach |
| `LOW` | [`qiita.com/torat3158/items/33065133735c4b19345c`](https://qiita.com/torat3158/items/33065133735c4b19345c) | Feb 3, 2025 (JP): legacy GH Actions `coverage.out` | Go `coverage.out` | Modern SHA-pinned Action | Skip outreach |
| `LOW` | [`dev.to/mirrorsan/...-27hn`](https://dev.to/mirrorsan/ep-2-linting-testing-and-coverage-in-your-first-go-project-pipeline-27hn) | Aug 2025: Go GitLab CI `coverage.out` artifact | Go `coverage.out` (CLI) | CLI diff in GitLab CI | Optional GitLab recipe ref |

### 6. Online/Remote-Only Go Groups & Creators (`13` net-new — zero in-person events)

| Rank | Venue / Creator & URL | Activity & Relevance | Rules / Agent vs Owner | Next Action |
| --- | --- | --- | --- | --- |
| `HIGH` | [Golang Melbourne (online series)](https://www.meetup.com/golang-mel/) | `2,276` members; Dec 10, 2026 *"Testing & trust: AI-assisted tests"* | Welcomes informal online screen-shares; **owner-only** Meetup DM | Offer 5-min online demo *(online sessions only)* |
| `HIGH` | [Gophers Cameroon / West & Central African Gophers](https://www.meetup.com/west-central-african-gophers/) | `156` members; virtual meetups + Discord; microservice testing | Host DM on Meetup; **owner-only** | Pitch 10-min virtual lightning talk |
| `HIGH` | [Chris Elder — `Golang for Devs` (YT)](https://www.youtube.com/@chriselderxyz) | `1.64K` subs; active Dec 2026; *"Testing in Go Is Easier Than You Think"* | YT comments / X; AI-friendly; **owner-only** | Video topic tip w/ `spf13/cast` + `go-opentype` |
| `MEDIUM` | [Thursday Go (remote)](https://www.meetup.com/thursday-go/) | `192` members; weekly Zoom mob-programming (Go tests) | **Explicit human-only / anti-AI-autopilot**; **owner-only** | Attend human-first; no pitch |
| `MEDIUM` | [Gophers LATAM (Discord + GH)](https://github.com/gophers-latam) | Active Nov 2026; Spanish-speaking Discord + `awesome-latam` | CoC in repo; Spanish preferred; **owner-only** | Share short tip / check PR rules |
| `MEDIUM` | [HuseyinCodes / Huseyin Babal (YT/Twitch)](https://www.youtube.com/@huseyincodes) | Active Dec 2026 (*Go 1.28*, profiling, microservices) | Profile README email; **owner-only** | Short tip linking `go-ci-artifacts-trio.md` |
| `MEDIUM` | [Dreams of Code (YT)](https://www.youtube.com/@dreamsofcode) | `211K` subs; Go/CLI/testing workflows | Human-crafted tool preference; **owner-only** | Wait for external user proof |
| `MEDIUM` | [packagemain — Alex Pliutau (YT)](https://www.youtube.com/@packagemain) | `21K+` subs; Go CI/backend tools | `packagemain.tech` contact; **owner-only** | Concise CI video tip |
| `MEDIUM` | [JetBrains GoLand Livestreams](https://blog.jetbrains.com/go/category/livestreams/) | Go 1.26 / 1.27 release parties & tooling webinars | Curated, no open CFP; **owner-only** | Tip after external adoption |
| `MEDIUM` | [Bitfield Consulting — John Arundel](https://bitfieldconsulting.com/) | Active 2026 Go testing author & coach | **Human-first / skeptical of AI**; **owner-only** | Factual note on `go-opentype` / `spf13/cast` |
| `LOW` | [Backend Banter (Boot.dev)](https://podcastaddict.com/podcast/backend-banter/7442369) | Ep 83 Nov 2026; Go/CI/backend podcast | Creator channels; **owner-only** | Pitch after 2–3 user stories |
| `LOW` | [Melkey (YT/Twitch)](https://www.youtube.com/@MelkeyDev) | `~69K` YT subs; Go backend OSS | Stream/Bluesky; **owner-only** | Low-priority mention |
| `LOW` | [Alex - a1crew (YT)](https://www.youtube.com/@Alex-a1crew/videos) | `29.2K` subs; Dec 2026 Go/AI engineering | YT comments; **owner-only** | Optional comment |

### 7. `$0`-Eligible Newsletters, Directories & Catalogs (`12` net-new)

| Rank | Venue & URL | Audience / Activity | Rules / Cost / Agent vs Owner | Next Action |
| --- | --- | --- | --- | --- |
| `HIGH` | [`GopherDaily` (`bigwhite/gopherdaily`)](https://gopherdaily.tonybai.com/) | `1,068★`, active `2026-12-25`, LLM-assisted daily Go digest | `$0`, no anti-AI ban, Discussions `#3` open; **owner-only** | Post English Go-tooling note |
| `HIGH` | [`Terminal Trove`](https://terminaltrove.com/submit/) | Active Nov 2026; `Testing`/`Diff`/`Go` tags (accepts Python CLIs) | `$0` queue (skip `$199` express); needs PNG screenshot; **owner-only** *(verify URL in browser first)* | Capture diff PNG & submit |
| `HIGH` | [`Dev Resources` (`marcelscruz/dev-resources`)](https://devresourc.es/) | `1,394★`, active `2026-12-24`, `9k` biweekly newsletter | `$0` web queue (skip `$49`) or `/resources` PR; **owner-only** | Submit free queue or PR |
| `HIGH` | [`cicdops/awesome-ciandcd`](https://github.com/cicdops/awesome-ciandcd) | `2,017★`, pushed `2026-04-14`, `## Coverage` section | `$0`, no AI ban; README lists PR/`itech001@126.com`; **owner-only** | Open minimal PR under `## Coverage` |
| `MEDIUM` | [`Zenn.dev #go`](https://zenn.dev/topics/go) | `6,892` Go articles, active `2026-12-25` | `$0`, JP strongly expected; **owner-only** | Optional JP case-study article |
| `MEDIUM` | [`Qiita #go`](https://qiita.com/tags/go) | Active Dec 2026 Advent Calendar | `$0`, JP expected; **owner-only** | Cross-check vs Zenn (use canonical) |
| `MEDIUM` | [`Golang Brasil`](https://golang.com.br/) | Active `2026-12-24`, PT-BR Go portal | `$0`, no explicit tip form; **owner-only** | Low-pressure PT-BR inquiry |
| `MEDIUM` | [`Better Dev Link`](https://betterdev.link/) | Issue 301 `2026-10-19`, indie weekly OSS roundup | `$0`; `/submit` 404 — check footer/RSS first; **owner-only** | Verify curator contact |
| `MEDIUM` | [`StackShare`](https://stackshare.io/) | DR 80 dev-tool directory | `$0` free tier, login needed; **owner-only** | Free brand/category listing |
| `LOW` | [`ほぼ週間Go言語`](https://zenn.dev/baleenstudio) | JP weekly Go digest on Zenn (`2026-09-14`) | `$0`, no tip form; passive | Organic pickup via Zenn |
| `LOW` | [`Tora Tech Blog`](https://dev.tora-tech.com/en/) | EN/VI/JA digest, active `2026-12-25` | `$0`, generic contact form; **owner-only** | Low priority |
| `LOW` | [`onmyway133/awesome-cli`](https://github.com/onmyway133/awesome-cli) | `10★`, pushed `2026-03-26` | `$0`, GH PR `403`; **owner-only** | Low priority |

### 8. Educational Guides, Tutorials & Non-`awesome-go` Lists (`10` net-new)

| Rank | Public Source URL | Topic / Updated | CoverWhy `v0.6.1` Delta | Policy / Next Action |
| --- | --- | --- | --- | --- |
| `HIGH` | [`TheJambo/awesome-testing`](https://github.com/TheJambo/awesome-testing) | `2,447★`, merged PR `2026-12-25` | Adds zero-dep Go coverprofile diff + `contents: read` Action | CC0 PR, 1 item, no AI ban; **owner GH PR** |
| `HIGH` | [`OneUptime/blog` — coverage reports](https://github.com/OneUptime/blog/blob/master/posts/2025-12-20-code-coverage-reports-github-actions/README.md) | Updated `2026-06-23` (`125★`) | Native `.out` diff + denominator-shift note vs LCOV/`CODECOV_TOKEN` | Explicitly invites PR edits; **owner GH PR** |
| `HIGH` | [`OneUptime/blog` — Go CI pipeline](https://github.com/OneUptime/blog/blob/master/posts/2025-12-20-go-ci-pipeline-github-actions/README.md) | Updated `2026-06-23` (`125★`) | Exact `Fraction` check vs `awk`/`bc -l` + token-free option | Explicitly invites PR edits; **owner GH PR** |
| `MEDIUM` | [`kashifkhan0771/awesome-go-learning`](https://github.com/kashifkhan0771/awesome-go-learning) | `4★`, pushed `2026-11-05` | Free case-study link explaining denominator jumps | PR w/ author disclosure; **owner GH PR** |
| `MEDIUM` | [`invezoro.in/learn/go/coverage-and-tooling`](https://www.invezoro.in/learn/go/coverage-and-tooling) | Updated `2026-11-11` | Stops at `cover.out`; lacks base-vs-head diff | Contact form; **owner-only** |
| `MEDIUM` | [`tutorialedge.net/golang/go-testing-guide/`](https://tutorialedge.net/golang/go-testing-guide/) | `2026-03-07` | Single-run only; omits PR delta/scope shifts | `support@tutorialedge.net`; **owner-only** |
| `MEDIUM` | [`creuto.com/github-code-coverage-vs-codecov`](https://creuto.com/github-code-coverage-vs-codecov) | `2026-12-06` | Only compares two paid tools; misses free native `.out` | `hello@creuto.com`; **owner-only** |
| `MEDIUM` | [`startearly.ai/post/code-coverage-tools-comparison/`](https://www.startearly.ai/post/code-coverage-tools-comparison/) | Updated `2026-08-30` | Flags denominator distortion, omits Go `.out` diff tool | Contact form; **owner-only** |
| `MEDIUM` | [`leapcell.io/blog/enhancing-go-code-quality-with-vet-and-cover`](https://leapcell.io/blog/enhancing-go-code-quality-with-vet-and-cover) | `2025-08-09` (EN/JA/KO/DE) | Advises before/after compare with no zero-service CLI | Contact page; **owner-only** |
| `LOW` | [`DhanushNehru/Ultimate-Go-Resources`](https://github.com/DhanushNehru/Ultimate-Go-Resources) | `23★`, pushed `2025-12-07` | No testing section yet; PR `#3` unmerged | Low priority |

---

## Dropped, Prior-Round Overlap & Reference-Only Log (`21` rows — Do Not Re-Hunt)

- **Prior-round / exclusion overlaps (`9`):** `daily.dev/squads/golangdevs`, `Bluesky #golang`, `Mastodon @golang@hachyderm.io`, `go podcast()`, `ByteSizeGo`, `ligurio/awesome-ci`, `goodwearrinfo-aryan/awesome-go-testing` *(coordinator call if revisiting)*, `uhub/awesome-go` (`awesome-go` variant), `quii/learn-go-with-tests`.
- **Competitor / reference-only / non-fit (`12`):** `vladopajic/go-test-coverage`, `fgrosse/go-coverage-report`, `getotterwise.com`, `testchimp.io`, `github/docs` (`code-coverage`), `johnbillion/awesome-github-actions-security` (needs genuine external user), `gitlab-org/gitlab-pages` (`coverage.html` only), `codeberg.org/kejne/covgate` (peer tool), `kennyjsa/kluzo#69` (*"sem ferramenta nova"*), `egoisutolabs/goxlint#54` (needs Codecov badge), `colobu.com` (no tip form), `FossHub` (GUI binaries).
- **Hard-excluded platforms/policies verified this wave:** Stack Overflow (policy bans generative AI), `Habr` & `LWN.net` (strict anti-AI bans), `Ministry of Testing` (paid membership required), `free-for-dev` (SaaS only), `Bitbucket Cloud` (Issues sunset Aug 2026), `SourceHut` (`401`), `Go Forum` (pending mod on `Releases`), `r/golang` (Rule 12 anti-AI), `Lobsters`, `studygolang`/`eddycjy`/`talkgo`/`gocn.vip`/`aprendagolang` (dead/TLS/spam), `vayupress.com` (AI-hallucinated flags).

## Checkpoint Resumption Instructions
1. Start from **Batch 1 Top 20** above (`rhysmcneill/helm-semver#2` artifact expires **`2026-12-30T10:31:45Z`**!).
2. Keep `docs/adoption-tracker.md` strictly separate from this pipeline — move a repo into *External Adoption* **only** upon verifiable independent user trial/install/workflow/repeat-use evidence.
3. Moot handles recurring 30-min reply monitoring across live threads; Antigravity does not poll continuously while inactive.
