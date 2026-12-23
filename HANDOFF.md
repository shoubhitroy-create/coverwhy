# CoverWhy — Current Handoff (`v0.5.0`)

*Last updated: 2026-12-23*

## Repository State
- **Latest `main` before PR #9:** `b2ebc74b6dec2207cf8a2832799b47e2697eaeec` (includes PR #2, PR #4, PR #5, PR #6, PR #8, and merged PR #7 with final security fixes).
- **Cached-baseline workflow pin:** `examples/cached-baseline-*.yml` are pinned directly to `b2ebc74b6dec2207cf8a2832799b47e2697eaeec` (immutable, non-self-referential commit containing `baseline.py` and all security hardening fixes).
- **Release:** `v0.5.0` prepared on `release/v0.5.0` (PR #9 retargeted to `main`).

## Modules & Entry Points
- `coverwhy.py` (`coverwhy`) — Go coverprofiles & Python `coverage.py` JSON comparison, single-profile, directory mode, exact `Fraction` thresholds, CSP-locked HTML export, honest net-count verdicts.
- `pydiff.py` — Optional source-aware Python coverage diff (`--diff PATCH`, `--source-root DIR`).
- `baseline.py` (`coverwhy-baseline`) — Immutable cached-baseline manifests, SHA-256/provenance/freshness verification, safe REST artifact retrieval (same-origin pagination, scoped download Authorization, required server `created_at`, strict zip mode/size/duplicate checks), and fork-safe workflow helpers.
- `summary.py` — Bounded, HTML-escaped GitHub Action job summary runner (`action.yml`).

## Remaining Milestones
- Run one live fork-PR smoke test of the cached-baseline workflow pair on a consuming repository (not yet executed against a live external fork).
- Gather genuine independent developer testing, bug reports, and recurring real-world usage.
