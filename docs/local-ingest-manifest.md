# Experimental local report inventory and immutable ingress validation

The standalone source module `coverwhy_ingest` validates the **exact expected inventory** of saved coverage report bytes for one declared run. It does not parse those report formats, combine coverage, execute project commands, access a service, authenticate a repository/tenant, create a durable upload record or install anything. A complete receipt establishes byte/size identity with the supplied trusted inventory, not test execution, valid coverage, source revision, authorization, or a gate result.

## Declare the entire expected inventory before ingesting

The caller establishes a trusted run identity and captures the exact byte size and SHA-256 of each known expected artifact in a trusted producer context. A hash written by an untrusted uploader does not independently prove report provenance or authorization. The expected inventory includes every group and report ID, even if a report file has not arrived yet; do not silently drop a missing expected group/report.

The input JSON schema `coverwhy-ingest-manifest-v1` uses exact fields, for example (replace the SHA placeholder with the actual lowercase 64-hex digest and the example size with the actual expected positive byte length):

    {
      "schema": "coverwhy-ingest-manifest-v1",
      "project": "fixture",
      "repository": "example/project",
      "branch": "feature/coverage",
      "commit": "aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa",
      "run_id": "run-1",
      "scope": "coverage/project",
      "expected_flags": 1,
      "flags": {
        "unit": {
          "format": "lcov",
          "expected_reports": 1,
          "reports": {
            "shard-1": {
              "path": "reports/unit.info",
              "size": 156,
              "sha256": "<exact trusted artifact SHA-256>"
            }
          }
        }
      }
    }

Each flag must explicitly use an existing strict policy report format (go, coverage-py, lcov, cobertura, jacoco, gcov-json, jacoco-grouped). The exact declared native format is preserved without conversion; accepting the inventory does not add support for new formats to any downstream aggregate or service. Report logical IDs are scoped to their flag, not inferred from filenames. The project, run, repository, branch and scope IDs use bounded ASCII path-like identifiers; the exact commit is a full lowercase 40/64-hex Git object ID. The scope string is an opaque caller-defined selection identity, not an authenticated Git tree or policy configuration. There is no normalization of branch aliases, repository aliases, or Git object provenance. Flag keys are limited to 45 characters to fit the strict policy collector.

Report paths must be exact portable report-root-relative names **under the explicitly selected report directory**, not repository URLs, absolute paths, shell strings, parent traversal, private/secret names or links. No path guessing, discovery, globbing, arbitrary file fetch, hardlink/symlink following, or duplicate report content is allowed. Exact report paths, digests and logical IDs are retained. Case-fold and Unicode-normalization alias collisions are conservatively rejected even on a case-sensitive filesystem. Reusing a logical ID in different flags is legitimate if the reports are physically distinct with different expected digests. Same SHA-256 or same path across flags/reports is rejected rather than counted twice, even if a producer intended identical content. Missing/incorrect expected flag or report counts are malformed inventory (not evidence that omitted groups are clean).

The manifest is capped at 1 MiB, 32 flags, 64 report entries per flag, 128 total reports, existing per-report size limit, and 64 MiB total expected bytes. A later local parser/aggregator may impose smaller limits or refuse semantic input; ingress completion does not assert that every declared inventory is aggregatable.

## Validate and replay locally

    python -m coverwhy_ingest inventory.json --root ./report-spool > receipt.json

The `coverwhy-ingest-receipt-v1` JSON contains the normalized expected manifest, canonical semantic inventory SHA-256, sorted per-report identity/status, expected/verified counts, and explicit false run-identity and report-provenance verification fields. It contains no raw report data, test messages, absolute filesystem paths or credentials; nevertheless the relative paths and run identifiers are private evidence.

* rc0 / complete: each exact declared report was readable through the bounded protected local reader, and expected bytes, size and SHA matched.
* rc1 / incomplete: at least one expected file was unavailable/unsafe, shorter than declared, or digest mismatched. All aggregation bytes are withheld. Larger-than-declared input is refused by the read ceiling; its receipt can say unavailable/unsafe rather than disclosing additional filesystem details.
* rc2: malformed, duplicate/ambiguous, oversize or conflicting inventory/previous receipt. No JSON receipt or report bytes are accepted.

The same declared run may retry in a different trusted local storage root with the same exact relative report inventory. Read bytes are separately protected and hashed, not a claim of a globally atomic filesystem snapshot. Canonical serialization sorts JSON keys and logical report identities, so harmless manifest member ordering/whitespace does not change the identity.

If a prior receipt was independently retained in a trusted context, explicitly pass it to check retry/resumption:

    python -m coverwhy_ingest inventory.json --root ./report-spool --previous-receipt receipt.json > next-receipt.json

An unchanged complete retry yields exactly the same canonical receipt bytes. An incomplete receipt may resume only the same declared inventory as files arrive; a changed expected group, digest, relative path, commit, branch, project/run or scope conflicts and must not be appended to that run. A previous complete receipt never licenses missing or changed current bytes. A real service must independently enforce durable uniqueness/transactions, authentication, authorization, retention, and replay protection; this standalone local checker has no database, global history or authority over a claimed scope.

## API for a separate local aggregator

The source API `validate_manifest(data: bytes, report_root: Path, previous_receipt=...)` returns a frozen `IngestResult`. Its canonical `receipt_bytes` is deterministic; `receipt` yields a fresh JSON-safe copy. Only `complete is True` exposes a fully populated `reports_by_flag` mapping (flag → report ID → immutable bytes), with matching `formats`; otherwise the byte mapping is empty. `attempt` records local new/retry/resume observation but is not written into the canonical receipt, so the same complete inventory has byte-identical saved receipts. This metadata is caller-local rather than proof of global idempotence. A separate consumer must parse the accepted format bytes with its strict adapter, preserve per-flag/scope semantics, decline invalid or unsupported reports, and never reopen raw paths or treat the ingress receipt as a passing coverage check.

Local controlled tests include actual native coverage.py LCOV/JSON and Go coverprofile saved artifacts, deterministic retry/resume, partial/malformed groups, duplicate scope/path/digests, safe-link rejection, and malformed artifact bytes whose exact digest validates but whose report syntax remains the later parser's responsibility. No hosted service, real deployment or production multi-tenant security is claimed.
