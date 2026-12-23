# CoverWhy — Current Handoff (`v0.5.1` release candidate)

*Last updated: 2026-12-23*

## Repository State
- **Latest `main`:** `bc0939f9cf9eeb68459e8ecbfcdf86653e5d08f9` (includes PR #2, PR #4, PR #5, PR #6, PR #7, PR #8, PR #9, and PR #10).
- **Latest published release:** `v0.5.0` (`3620a938b1c8e5e1443fdc0f6cff19ceea1156ed`).
- **Prepared branch:** `release/v0.5.1` — incorporates PR #10, Marketplace Action rename (`CoverWhy Coverage Diff`), SHA-pinned `.github/workflows/publish-pypi.yml` (Trusted Publishing), `docs/case-studies/spf13-cast.md`, `docs/onboarding.md`, absolute PyPI README links, and `RELEASE_NOTES_v0.5.1.md`.
- **Cached-baseline workflow pin:** `examples/cached-baseline-*.yml` stay pinned to immutable commit `b2ebc74b6dec2207cf8a2832799b47e2697eaeec` (merged PR #7).

## Personal Steps Required Before Publishing
1. **GitHub Marketplace:** After merging/tagging `v0.5.1`, personally review and accept the GitHub Marketplace Developer Agreement on the Release UI (2FA required). Action name `CoverWhy Coverage Diff` has zero user/org/Marketplace collisions.
2. **TestPyPI → PyPI Trusted Publishing:** Register pending publisher `coverwhy` on TestPyPI first, create GitHub environment `testpypi`, run `workflow_dispatch: testpypi`, test install from TestPyPI, then register pending publisher on PyPI + create `pypi` environment (with required reviewer approval) and publish.
3. **Follow-up engineering backlog:** Handle `coverage.py 7.12+` / `branch_coverage: true` reports where module docstrings or executed `# pragma: no cover` `def` headers appear in `executed_lines` (discovered live on `cj81499/advent-of-code`).
