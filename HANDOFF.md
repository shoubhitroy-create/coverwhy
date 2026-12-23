# CoverWhy — Current Handoff (`v0.5.0` release candidate)

*Last updated: 2026-12-23*

## Repository State
- **Latest `main`:** `6271650c834b0cd73a35316850d12ff72d04ff6c` (includes PR #2, PR #4, PR #5, PR #6, and PR #8).
- **Open PR #7:** `feat/cached-baseline-workflow` @ `a30047d6d37495283fb303a301d36e867ac0df19` — merged with `main`, hardened against all audit findings, green hosted CI ([run `51398433033`](https://github.com/shoubhitroy-create/coverwhy/actions/runs/51398433033/job/158811095213)).
- **Release branch (`release/v0.5.0`):** prepared for approval — **not tagged or released yet**.
- **Latest published release:** `v0.4.0` (`246fec2287dd85f38ba59527ef6613e1137cc4d9`).

## Modules & Entry Points
- `coverwhy.py` (`coverwhy`) — Go coverprofiles & Python `coverage.py` JSON comparison, single-profile, directory mode, exact `Fraction` thresholds, CSP-locked HTML export, honest net-count verdicts.
- `pydiff.py` — Optional source-aware Python coverage diff (`--diff PATCH`, `--source-root DIR`).
- `baseline.py` (`coverwhy-baseline`) — Immutable cached-baseline manifests, SHA-256/provenance/freshness verification, safe REST artifact retrieval, and fork-safe workflow helpers.
- `summary.py` — Bounded, HTML-escaped GitHub Action job summary runner (`action.yml`).

## Before Publishing `v0.5.0`
1. Merge PR #7 (`feat/cached-baseline-workflow`) and `release/v0.5.0` after user review.
2. Tag `v0.5.0` on the merged release commit and replace `<COVERWHY_COMMIT_SHA>` in `examples/cached-baseline-*.yml` with that exact 40-char commit SHA.
3. Verify hosted CI and GitHub Pages deploy green on `main`, and publish the GitHub Release (only with explicit approval).
4. Optional next milestone: run one live fork-PR smoke test of the cached-baseline workflow pair on a consuming repository, and focus on genuine external adoption rather than adding unnecessary features.
