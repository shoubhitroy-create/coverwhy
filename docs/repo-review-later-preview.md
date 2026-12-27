# Later-wave repository review preview (10 developer decisions)

This isolated, additive source preview is not integrated into the installed
CoverWhy CLI, editor, browser, existing release or earlier expansion. Run
the module from the reviewed source checkout with a Python 3.9+ interpreter.
The analyzer reads only one or two explicitly selected ordinary unlinked
local files through the common evidence boundary; it never executes any
Git command, source code, shell, network call, package install, repository
scan, automatic repair or gate. Output is private-by-default advisory JSON.
Raw source, filenames, object IDs, identities, commit messages, signature
details, owners and producer messages are never echoed. Local anonymous
row/line positions refer to supplied evidence. The caller reviews before
sharing. Scalar counts may still disclose private information.

All ten routes answer a different developer decision than previous route
families: they do not add reasons, output formats, or minor switches as
separate capabilities.

| Route | Distinct decision and narrow contract |
|---|---|
| range-series-review | Did a rebased patch sequence omit, add, change or reorder paired commits? Native range-diff producer matching only; no semantic equivalence, object verification or inferred patch identity. |
| bisect-history-review | Do the saved default-good/bad session observations contradict or lack a single first-bad result? Supports one plain start and exact single-object good/bad/skip records. Custom terms, multiple histories and executed command strings are not supported. A recorded first bad commit is not a diagnosis of cause. |
| blame-attribution-drift | Did recorded attribution change for uniquely equal source lines across two explicitly selected same-scope files? Compare recorded object ID, unquoted origin filename token and original line privately. Repeated text, C-quoted origin spelling, uncommitted/ignored lines, changed/unmatched text or mixed hash widths are inconclusive. No author identity or proof of semantic continuity. |
| history-cochange | Which other recorded file slots frequently appear in commits touching explicitly selected changed paths? Uses only native no-renames log/numstat and name-only path receipt. No hidden dependency, impact guarantee or causal/architectural inference. |
| object-store-footprint | Did Git's reported loose/packed object counts and KiB storage counters change? No inferred reclaimable size, garbage-collection recommendation or file writes. Alternate stores are unverified. |
| object-integrity-receipts | Does saved fsck output record missing objects, broken links, errors or an unexplained status? Dangling/unreachable alone is not corruption; unsupported messages are inconclusive. An empty output alone is not a pass, and a recorded zero exit is not independent verification. |
| commit-attestation-review | Which selected commits lack an explicitly requested recorded signature status G or Signed-off-by trailer, and which record unknown/error signature states? Observes reported status/trailer presence; no cryptographic verification, identity checking, authorship certification, DCO signing, or actual gate. |
| codeowners-coverage | Which selected changed-path slots have an owner in the last supported saved ownership rule, or show no owner? Root-anchored literal file/directory patterns, global * and simple *.ext suffix only; unsupported patterns/owner syntax may override, so overall evidence is limited. No active CODEOWNERS location selection, GitHub permission, real review assignment, email validity or general Gitignore implementation. |
| ref-shorthand-ambiguity | Do explicitly listed heads/tags/remote-tracking refs share exact shorthand names? Distinguish same and different recorded object IDs; no ref resolution outcome, current checkout or filesystem case-collision claim. |
| python-grammar-targets | Did before/after selected Python source grammar parse differently under requested supported target grammar versions? ast.parse feature_version is best effort on current interpreter. Selected known post-target syntax markers are separately reported (assignment expressions/positional-only parameters, match, exception groups and type-parameter/alias syntax); this is not exhaustive. Local 3.9 accepted a 3.8 assignment expression in best-effort 3.7 parsing, whereas newer local interpreters rejected it; the marker still reports the post-target observation. No actual app execution, imported code, native target, ABI/runtime/API compatibility or proof of valid program. |

## Quick replay

These fixtures are intentionally nonprivate. Commands below run only the
local analyzer (no Git execution). Invoke JSON output without extra flags
unless indicated.

    python -m coverwhy_repo_review_later range-series-review examples/repo-review-later/range-series.txt --scope-attested
    python -m coverwhy_repo_review_later bisect-history-review examples/repo-review-later/bisect.txt --scope-attested
    python -m coverwhy_repo_review_later blame-attribution-drift examples/repo-review-later/blame-before.txt examples/repo-review-later/blame-after.txt --scope-attested
    python -m coverwhy_repo_review_later history-cochange examples/repo-review-later/cochange-history.bin examples/repo-review-later/cochange-focus.bin --scope-attested
    python -m coverwhy_repo_review_later object-store-footprint examples/repo-review-later/objects-before.txt examples/repo-review-later/objects-after.txt --scope-attested
    python -m coverwhy_repo_review_later object-integrity-receipts examples/repo-review-later/integrity.txt --observed-exit 0 --scope-attested
    python -m coverwhy_repo_review_later commit-attestation-review examples/repo-review-later/commit-receipts.bin --require-signoff-trailer --scope-attested
    python -m coverwhy_repo_review_later codeowners-coverage examples/repo-review-later/owners.txt examples/repo-review-later/changed-paths.bin --scope-attested
    python -m coverwhy_repo_review_later ref-shorthand-ambiguity examples/repo-review-later/refs.txt --scope-attested
    python -m coverwhy_repo_review_later python-grammar-targets examples/repo-review-later/grammar-before.py examples/repo-review-later/grammar-after.py --target 3.7 --target 3.8 --scope-attested

Use a trusted workflow to save already selected, byte-preserving producer
evidence. Do not overwrite working files or export real credentials. Use
ordinary nonprivate receipt filenames (protected filenames and locations
are rejected by the existing shared helper). The native Git producers
accepted by route are documented in the table and fixture README.
NUL-delimited records **must remain binary exact**; editors or redirection
that recode them to UTF-16/text line splitting are unsupported. No live
Git command or fsck is necessary to replay the examples. Exit 0 means
advisory report produced (including review/inconclusive states), 2 invalid
or inaccessible evidence/input. Closed output pipes use the shared
boundary; output cap is the UTF-8 projection, not a promise about every
external encoding.

## Attribution and scope limits

Explicit scope attestation means the caller selected comparable intended
reports and knows the producer's range or projection; the analyzer does
not verify the actual repository identity or completeness. Distinct
metadata widths, absent/unknown states, unsupported producer fields and
incompatible grammar remain limited evidence. Two reads are not an atomic
snapshot. Default report detail cap 150, source cap 512 KiB, other input
cap 2 MiB, bounded record parsing. The implementation makes no user
adoption, native macOS/Windows, general Git release compatibility or
production readiness claim.
