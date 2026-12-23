# Technical Roadmap (3-Month Horizon)

Prioritized strictly by real developer friction and maintenance sustainability — **not** by feature count. Items marked *candidate* require demonstrated demand before implementation.

## Near-Term (Next 30 Days — Stabilization & First External Users)

### 1. Live external fork-PR validation of cached-baseline workflows
- **Demand evidence:** `examples/cached-baseline-*.yml` and `baseline.py` are verified locally and via mocked HTTP API tests, **not yet run on an external fork PR**.
- **Design:** Test save/restore/verify/fallback on a dedicated public throwaway test repo + real fork PR, document actual run logs, and fix any GitHub Actions API edge cases discovered.
- **Complexity / Maintenance:** Small / Low.
- **Alternatives:** Rerunning tests directly on `base.sha` (simpler for <2 min suites).
- **Acceptance criteria:** Public workflow run URLs showing (a) cache save on `push`, (b) verified restore on fork PR with `contents: read`, and (c) clean fallback on cache miss.

### 2. Support `coverage.py` JSON matrix combining ergonomics (`--combine-hint` / docs)
- **Demand evidence:** `axondeepseg/axondeepseg#943` and `ProteusLLP/proteusllp-actuarial-library#243` both run multi-OS / multi-Python matrices.
- **Design:** Document tested `coverage combine` recipe (per-OS vs unified) without turning CoverWhy into a hosted parallel upload aggregator.
- **Complexity / Maintenance:** Small (docs + CI smoke test) / Very low.
- **Alternatives:** Codecov parallel upload flags (better if per-job web diffs are required).
- **Acceptance criteria:** Copyable matrix workflow verified on a real multi-leg GitHub Actions run.

### 3. `pydiff` `--by-package` aggregation
- **Demand evidence:** Currently documented limitation in `README.md` (`--by-package` is unavailable with `--diff`).
- **Design:** Aggregate per-file `changed_covered` / `changed_missed` / `changed_excluded` / `changed_unmapped` counts by directory without inventing percentages when any file in the package has unmapped changed lines.
- **Complexity / Maintenance:** Medium / Low.
- **Alternatives:** `diff-cover` (XML only).
- **Acceptance criteria:** Unit tests covering mixed mapped/unmapped files, renames, and exact package sums matching overall `summary`.

## Mid-Term (60–90 Days — Demand-Gated Candidates)

### 4. Opt-in LCOV / Cobertura XML reader (*candidate — demand-gated*)
- **Demand evidence:** `axondeepseg#943` uses LCOV; `pytest-coverage-comment#185` and many Python/JS repos emit Cobertura XML.
- **Design:** Separate stdlib adapter modules (`xml.etree.ElementTree` with DTD/entity-expansion disabled / `defused`-style strict parser, rejecting external entities!). Keep each format's native unit labeled separately (never mixing LCOV lines, XML lines, and Go statements).
- **Complexity / Maintenance:** Medium–Large / Medium (format quirks & XXE safety).
- **Alternatives:** Asking users to pass `--cov-report=json` (zero code cost for Python!) or using `diff-cover` / `octocov`.
- **Acceptance criteria:** Ship **only** if >=2 independent developers ask for XML/LCOV after trying CoverWhy, with adversarial XML-bomb/XXE tests and native-tool parity checks.

### 5. Explicit `branch` metric mode for Python `coverage.py` JSON (*candidate — demand-gated*)
- **Demand evidence:** `cj81499/advent-of-code#962`, `rmoralespp/jsonl-diff#93`, `DiamondLightSource/vaxadium#42`, and `django-commons/django-click#61` all set `branch = true`.
- **Design:** Separate opt-in metric (`--metric branches`) reading `executed_branches` / `missing_branches` distinctly from executable lines, keeping `format` + `metric` incompatibility guards strict.
- **Complexity / Maintenance:** Medium / Low–Medium.
- **Alternatives:** `coverage report --show-missing` natively displays branch % on a single run.
- **Acceptance criteria:** Exact parity with `coverage.py` branch counts on real `branch = true` repos; zero change to default line-only mode.

### 6. Large-profile streaming & diagnostics (`>100 MB` Go / `>10 MiB` JSON)
- **Demand evidence:** `openvibely#2082` highlighted 1.1 GB `mode: set` Go profiles; browser UI caps inputs at 10 MiB.
- **Design:** Benchmark memory & runtime on 100k–1M+ blocks, document CLI streaming guidance, and add actionable hint messages when malformed/truncated profiles or non-`relative_files` paths cause disjoint comparisons.
- **Complexity / Maintenance:** Small–Medium / Low.
- **Alternatives:** Filtering generated files before `go tool cover`.
- **Acceptance criteria:** Documented reproducible benchmarks on realistic large fixtures with zero accuracy regression.

## Explicitly Out of Scope (Not Planned)
- Hosted SaaS servers, coverage badges, PR comment bots requiring broad write tokens, or user accounts.
- Replacing Codecov/Coveralls for org-wide historical trend dashboards.
