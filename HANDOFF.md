# CoverWhy — Current Handoff (`v0.5.1`)

*Last updated: 2026-12-23*

## Repository State
- **Latest published release before `v0.5.1`:** `v0.5.0` (`3620a938b1c8e5e1443fdc0f6cff19ceea1156ed`).
- **Cached-baseline workflow pin:** `examples/cached-baseline-*.yml` stay pinned to immutable commit `b2ebc74b6dec2207cf8a2832799b47e2697eaeec` (merged PR #7).
- **v0.5.1 additions (PR #11):** PR #10 performance/security fixes, `coverage.py < 7.13.1` overlap/non-statement fix (`coverwhy.py`, `pydiff.py`, `docs/index.html`) verified on `cj81499/advent-of-code`, Action rename to `CoverWhy Coverage Diff`, hardened SHA-pinned `.github/workflows/publish-pypi.yml`, three case studies (`spf13-cast.md`, `go-opentype.md`, `python-coverage-compatibility.md`), `docs/onboarding.md`, `docs/troubleshooting.md`, `docs/tester-program.md`, and `docs/adoption-tracker.md`.

## Personal Steps Required for Distribution
1. **TestPyPI → PyPI Trusted Publishing:** Register pending publisher `coverwhy` on `https://test.pypi.org` (owner `shoubhitroy-create`, repo `coverwhy`, workflow `publish-pypi.yml`, environment `testpypi`), create GitHub Environment `testpypi`, run `workflow_dispatch` with `repository = testpypi`, test install via `pip` / `pipx` / `uvx`, then register matching pending publisher on `https://pypi.org` + create GitHub Environment `pypi` (with required reviewer approval).
2. **GitHub Marketplace:** Enable 2FA if off, draft Release `v0.5.1` from `main` using `RELEASE_NOTES_v0.5.1.md`, check **Publish this Action to the GitHub Marketplace** (`CoverWhy Coverage Diff`), accept the Developer Agreement personally, and publish.
