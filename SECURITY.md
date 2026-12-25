# Security Policy

## Supported Versions

| Version | Supported |
| --- | --- |
| `0.6.x` (latest release / `main`) | Yes |
| `< 0.6.0` | No — upgrade to the latest release |

For the optional REST artifact download command (`coverwhy-baseline fetch-artifact`), require v0.6.3 or newer. Avoid this command on earlier versions. Standalone coverage comparison and local manifest verification are separate operations.

## Reporting a Vulnerability

Please report security issues **privately** rather than opening a public GitHub issue:

1. Open a private advisory via GitHub Security Advisories: `https://github.com/shoubhitroy-create/coverwhy/security/advisories/new` (if enabled on the repository).
2. If private advisories are unavailable, email `shoubhitroy@gmail.com` with subject **`[SECURITY] CoverWhy: <short summary>`**.

Include:
- Affected component (`coverwhy.py`, `pydiff.py`, `baseline.py`, `summary.py`, `action.yml`, or `docs/index.html`) and version/commit SHA.
- A minimal anonymized proof of concept (never send private source code or tokens).
- Expected vs actual security impact.

Because CoverWhy is maintained by a single student maintainer, initial acknowledgement is best-effort (target: within 72 hours) with no SLA or bug bounty.

## Security Model & Scope

CoverWhy is designed to process **untrusted coverage reports and fork PR metadata safely**:

- **Zero runtime dependencies & offline execution:** No network calls, telemetry, or third-party uploads in `coverwhy.py`, `pydiff.py`, `summary.py`, or `docs/index.html`.
- **HTML / Markdown escaping & CSP:** Standalone `--html` exports and `docs/index.html` enforce strict Content-Security-Policy (`default-src 'none'`; browser UI allows inline script/style only with no external origins). Profile paths and labels are escaped (`html.escape()` / `esc()`). GitHub Action summaries bound rows/path lengths and escape untrusted text.
- **New report formats (unreleased):** LCOV and Cobertura input is capped at 32 MiB; Cobertura refuses entity declarations and DTD subsets and never fetches anything. Parsing a report near the limit can use about 1 GB of memory, and a deliberately crafted Cobertura file about 2 GB.
- **GitHub Action safety:** Workflows run on `pull_request` (never `pull_request_target`) with `permissions: contents: read` and pass untrusted context values through `env:`, not raw shell interpolation.
- **Cached baseline verifier (`baseline.py`):** Verifies SHA-256 manifests binding commit/tree/repository/branch/format/metric/config hashes, rejects zip-slip, duplicate members, symlinks/special Unix modes, and cumulative decompressed byte bombs (not just declared ZIP header sizes), strips `Authorization` on cross-origin redirects, and enforces server-side timestamp checks.
- **Supply chain:** Release workflow (`.github/workflows/publish-pypi.yml`) uses SHA-pinned actions and OIDC Trusted Publishing restricted to non-draft, non-prerelease `refs/tags/v*` tags.
