# Experimental offline Checks API request assembly

The standalone source command `coverwhy_check_annotation_plan` assembles two **trusted, already-produced local artifacts** into API-shaped request bodies, never sends them:

* The original `coverwhy_pr_check_preview --format github-check-run` create body. Keep its original emitted bytes, native test status, and strict policy exit status.
* The `coverwhy_annotations --output-format github-checks` JSON annotation plan from complete source-bound evidence. Keep the exact patch bytes and plan bytes.

Independently establish the expected immutable candidate commit, the exact patch for that commit and the trusted producer identities/run before generation. Capture the SHA-256 of the patch, create body and annotation plan at production time in a trusted context. A digest copied from an untrusted upload or calculated only after retrieval is **not** independent evidence of provenance. The assembler checks exact byte identities, patch-digest agreement and check-head agreement; there is no claim that those inputs are authentic, generated on a particular head or attributable to a real CI run. The caller must establish that association. Do not trust an arbitrary artifact produced in an untrusted PR to supply any of the expected metadata.

Example with the already-trusted expected values in local shell variables:

    python -m coverwhy_check_annotation_plan check-body.json annotations.json \
      --expected-head "$TRUSTED_HEAD" \
      --expected-patch-sha256 "$TRUSTED_PATCH_SHA256" \
      --expected-body-sha256 "$TRUSTED_BODY_SHA256" \
      --expected-annotation-sha256 "$TRUSTED_ANNOTATIONS_SHA256" > request-plan.json

This command returns success when assembly is valid, not when tests/gates pass. It reuses the fixed original-body receipt validator, reconstructs the only accepted summary and declared outcome, and preserves the validated conclusion exactly. It rejects an altered or noncanonical body, mismatched expected hashes/head, duplicate JSON members, malformed or oversized annotation batches, duplicate/out-of-order coordinates, arbitrary messages, protected paths, and unverified or withheld/truncated annotation evidence. The original annotation exporter can return advisory observed subsets and cap overflow; this stricter assembly route deliberately rejects those plans rather than conceal omitted review evidence. Narrow the original explicitly selected report/patch scope only when it is genuinely the desired review scope; never silently redefine a full project gate. A valid complete plan with zero warnings yields the unchanged original create body, not proof of passing coverage.

The output envelope `coverwhy-check-annotation-assembly-v1` contains:

- `create_body`: the original fixed completed check name, head, conclusion and output title/summary, with up to 50 advisory annotations in `output.annotations` if present.
- `update_bodies`: zero or one subsequent request body, containing only the same fixed title/summary and remaining up to 50 annotations under `output`. The total never exceeds 100. These updates **do not** change status or conclusion.
- Matching original input digests, caller's expected head and patch digest, annotation count, and explicit false posting/network/report-provenance flags. No server ID is fabricated.

GitHub's [Checks REST API](https://docs.github.com/en/rest/checks/runs) limits annotation arrays to 50 per request and appends annotations on updates. An authorized, separate publisher would need to send only the relevant request body, obtain the actual Check Run ID from the create response, independently bind that response and ID to the intended repository/head/run, then target that real ID for any update. Never blindly retry an annotation update: appends can duplicate records. The original, annotation-free request is the input to the separate offline receipt validator; the enriched body is deliberately not a replacement for the existing trusted recipe's fixed body/digest/marker contract. No tokens, remote requests, posting, status management or credential handling are part of this module.

Check annotations necessarily disclose approved source-relative paths if later sent to GitHub. Review the paths before sharing. Only fixed warning messages and source-bound single-line coordinates are carried; no raw source or checker detail. Even a correctly assembled request does not certify coverage-report provenance, demonstrate hosted deployment, authorize a merge or replace the native/strict CI gate.

The controlled local tests replay actual saved native LCOV evidence against its matching source bytes and a reconstructed two-commit local Git fixture. They also use explicitly synthetic batch/negative controls. Neither real hosted Check Runs nor native Windows/macOS execution are asserted. This standalone source module requires separate packaging/release review before any installed-availability claim.
