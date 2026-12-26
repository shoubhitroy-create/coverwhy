# First-User Support Playbook

Short operational guide to take a willing developer from their first question to their first useful `coverwhy` comparison — with minimal back-and-forth and zero private data shared.

> **Privacy rule (always state first):** Never ask for tokens, credentials, private source code, or confidential coverage reports. Request only the format, tool version, exact command, and a public link or tiny anonymized snippet.

## 1. Pick the Right Route (First 60 Seconds)

**Install (CLI, zero runtime deps, Python 3.9+):** Use v0.7.0; the optional REST artifact download requires v0.6.3 or later.
```bash
python3 -m pip install coverwhy==0.7.0   # or: pipx install coverwhy==0.7.0
coverwhy --version                        # expected: coverwhy 0.7.0
```
*(The standalone coverage Action examples do not invoke REST artifact download.)*

| User situation | Fast route | Link |
| --- | --- | --- |
| **Go** (`go test -coverprofile=...`) | `coverwhy base.out head.out --by-package` (or single profile: `coverwhy coverage.out --by-package`) | [`examples/walkthrough/go-shrink-jump/`](../examples/walkthrough/go-shrink-jump/) |
| **Python** (`coverage.py` / `pytest-cov`) | `coverage json -o coverage.json` then `coverwhy base.json head.json --by-package` (add `--diff PATCH --source-root DIR` for line identity) | [`examples/walkthrough/python-excluded-jump/`](../examples/walkthrough/python-excluded-jump/) |
| **LCOV or Cobertura** | `coverwhy earlier/lcov.info later/lcov.info --explain` (or pass two Cobertura XML files) | [Format guide](formats.md) |
| **JUnit XML** (outcomes & timing, CLI-only) | `coverwhy-tests base.xml head.xml --json` (add `--comparable --fail-on-regression` only when scopes match) | [`docs/test-health.md`](test-health.md) |
| **No-install browser** (coverage only) | Drag one or two same-format Go, coverage.py JSON, LCOV or Cobertura files into https://shoubhitroy-create.github.io/coverwhy/ (stays in tab, CSP `default-src 'none'`, 10 MiB cap; **no JUnit UI**) | [`docs/index.html`](index.html) |

## 2. Incompatible Format vs Genuine Bug (Fast Triage)

Ask these **three questions max** before debugging:
1. **What file & producer version?** (`go version`, `coverage --version`, or the JUnit generator and reporter versions; compare with the [tested producers](test-health.md)).
2. **Exact command & exit code?** (`0` = ok, `1` = policy/threshold failure, `2` = invalid input/format/option).
3. **First 5 lines of stderr** (with paths/names sanitized).

Common non-bug cases:
- **XML passed to `coverwhy`:** Cobertura is a coverage format; JUnit is a test-result format. Use `--tests old-tests.xml new-tests.xml` with two coverage reports, or `coverwhy-tests` for compatible JUnit files alone.
- **Mixing Go + Python:** rejected intentionally (statements ≠ executable lines).
- **`.coverage` SQLite file instead of JSON:** run `coverage json -o coverage.json` first.
- **Test-result formats:** check the [producer and limitation table](test-health.md). Do not equate JUnit XML with other XML formats such as .NET TRX, or assume an advisory comparison meets the standalone command’s stricter requirements.
- **Python `branch = true`:** CoverWhy scores **executable lines** only and flags branch presence; it does not silently mix branch arcs into line percentages.
- **Windows vs Linux path mismatch:** set `relative_files = true` in `coverage.py` or pass `--normalize-separators` to `coverwhy`.

Full error list: [`docs/troubleshooting.md`](troubleshooting.md).

## 3. Feedback Categories (Triage Labels)

| Code | Category | Action |
| --- | --- | --- |
| **A** | Documentation confusion | Fix the wording/example right away |
| **B** | Installation / environment problem | Give exact venv/`pipx`/`uvx`/PowerShell command; check PyPI metadata note |
| **C** | Unsupported report format | State honestly; do not hack around or promise unverified runners |
| **D** | Incorrect or misleading output | Capture minimal anonymized reproducer + regression test before smallest fix |
| **E** | Request for new feature | Log evidence in tracker; do not start speculative engineering |
| **F** | Lack of product relevance | Thank them, record honestly, stop following up |

Route voluntary feedback to [`.github/ISSUE_TEMPLATE/feedback.yml`](https://github.com/shoubhitroy-create/coverwhy/issues/new?template=feedback.yml):
1. What problem were you trying to solve?
2. How long did the first useful result take?
3. What was confusing or unhelpful?
4. Did the report reveal something you would not otherwise have noticed?
5. Would you choose to use it on another revision? Why or why not?

## 4. Clean Rollback

- **Local CLI:** `python3 -m pip uninstall coverwhy` (or `pipx uninstall coverwhy`).
- **GitHub Action:** remove the single `uses: shoubhitroy-create/coverwhy@2548f26e808fe3e44eaa362243ef70e82a9cfcb3 # v0.7.0` step. No secrets, webhooks, or external services are created.

## 5. Follow-Up Discipline (Converting Trials Without Pressure)

- After a confirmed first run, ask **once** whether it revealed anything their existing output did not, and offer a second comparison on a later PR/revision if useful.
- Only if they want CI integration, share the smallest reversible advisory workflow using their existing report file (no forced migration, no blocking threshold initially).
- If they prefer native tooling or do not reply, record honestly and stop. Never ask for stars or endorsements.
