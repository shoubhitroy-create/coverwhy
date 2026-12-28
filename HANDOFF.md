# CoverWhy — Current Handoff (`v0.6.3`)

*Last updated: 2026-12-25*

## Production State (`v0.6.3`)
- **Latest published release & `main`:** `v0.6.3` (`9a7c27d605060256c89d009da88c5380f9ef568a`), published `2026-12-25T17:27:31Z` (GitHub Release: [`v0.6.3`](https://github.com/shoubhitroy-create/coverwhy/releases/tag/v0.6.3)).
- **PyPI (`coverwhy`):** `0.6.3` live via OIDC Trusted Publishing (`.github/workflows/publish-pypi.yml`, run [`51821857972`](https://github.com/shoubhitroy-create/coverwhy/actions/runs/51821857972); uploaded `2026-12-25T17:29Z`; versions `0.6.0`–`0.6.3`, none yanked, `requires-python >= 3.9`, MIT, zero runtime deps).
  - Wheel SHA-256 (`coverwhy-0.6.3-py3-none-any.whl`): `daf6c6b8b38e82288349e07a44eaa23e63f77acc9bd828b521f813ca19e8279d`
  - Sdist SHA-256 (`coverwhy-0.6.3.tar.gz`): `35d212af598483730731714f62acccd88c59c659940ba279954ca2e3d6892ec5`
- **GitHub Marketplace:** [`CoverWhy Coverage Diff`](https://github.com/marketplace/actions/coverwhy-coverage-diff) (categories: `Code quality`, `Testing`) lists `v0.6.3` as `Latest`. Action runtime (`summary.py`) is unchanged from `v0.6.2` (`bc50f37efe829a8dfab87a5bd0df11233ce9faca`); `v0.6.3` hardens Windows destination handling in `baseline.py` for `coverwhy-baseline fetch-artifact`.
- **GitHub Pages Demo:** [`https://shoubhitroy-create.github.io/coverwhy/`](https://shoubhitroy-create.github.io/coverwhy/) matches `docs/index.html` (`VERSION="0.6.3"`, strict `default-src 'none'` CSP, zero external requests).
- **Supported formats in production `v0.6.3`:** Go coverprofiles (statements), Python `coverage.py` JSON v2/v3 (executable lines; optional Python-only `--diff` / `--source-root`), and optional standalone `coverwhy-tests` CLI for JUnit XML (no browser test-health UI).

## Open PRs & Pending Release Work
- **Draft PR [`#52`](https://github.com/shoubhitroy-create/coverwhy/pull/52) (`integration/v0.7.0`):** Unreleased candidate — do **not** advertise `v0.7.0` features as live until reviewed, merged, released on GitHub/PyPI/Marketplace, and synced across docs/demo.
- **External contributor PRs:** [`#18`](https://github.com/shoubhitroy-create/coverwhy/pull/18) (`--show-unchanged`) and [`#37`](https://github.com/shoubhitroy-create/coverwhy/pull/37).
- **Superseded/older open owner PRs (`#19`–`#26`, dated `2026-12-24`):** Key files already exist on `main`; owner should diff and close/triage these before opening follow-up PRs touching `README.md`, `docs/quickstart.md`, `docs/onboarding.md`, `docs/cached-baseline.md`, `docs/troubleshooting.md`, `docs/tester-program.md`, `docs/adoption-tracker.md`, or `examples/*.yml` (many of which still pin `v0.6.2` SHA `bc50f37...` or carry pre-publish `"once available"` text).
- **Public adoption snapshot (see [`docs/adoption-tracker.md`](docs/adoption-tracker.md), pending reconciliation PR):** `0` verified independent external trials, installations, workflows, or repeat users as of `2026-12-25`. Keep local reproductions, internal QA runs, and unsent prospect lists strictly separate from real external adoption.
