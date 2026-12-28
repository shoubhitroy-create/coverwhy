# Phase 3 explicit native untracked-file inclusion

This additive preview helper extends the existing trusted local Git acquisition only when the caller explicitly sets include_untracked=True. No existing analyzer or current phase-two package is changed.

    from pathlib import Path
    from coverwhy_git_untracked import acquire_git_diff_with_untracked
    result = acquire_git_diff_with_untracked(
        Path("trusted-project"), mode="working-tree", include_untracked=True
    )

Use result.patch as the existing immutable GitPatch contract, and preserve the accompanying receipt: inclusion_requested, included_files, textual_added_lines, opaque_files, snapshot_sha256, atomic_snapshot=False. The helper deliberately does not verify report provenance. Its synthetic added-file hunks refer to the captured working-tree bytes and candidate source line positions, not to a simulated staged blob or index/permission state. The patch object contains selected source text internally; do not print it into logs or send it externally. JSON summaries should expose counts/digests, not raw patch text.

Scope is strictly mutable working-tree or unstaged when opted in. Staged, committed and merge-base scopes cannot mix untracked working-tree files. Default behavior is the existing native Git acquisition: it can detect omitted untracked paths but does not read them. Actual native Git enumerates nonignored untracked files via a bounded NUL-terminated inventory, never a recursive Python directory scan. Existing Git offline, exact-root, configured-filter, unmerged-index and hidden-tracked-file protections remain in effect. Ignore rules are honored. No source files are executed, added to the index, modified, fetched or posted.

Only explicit trusted unlinked local roots and canonical safe repository-relative names are accepted. The shared anchored protected reader rejects private components, symlinks, hardlinks, reparse/remote Windows paths and unstable file identity. Any unsafe, oversized, disappeared or ambiguous input rejects the entire opt-in capture rather than silently removing it from scope. Case-insensitive aliases are rejected conservatively. A staged deletion that appears again as an untracked file is ambiguous in a combined working-tree patch and is rejected; the separate index-to-worktree unstaged scope can add the untracked path.

Limits: at most 128 untracked files, 1 MiB per file, 8 MiB total selected source, 200,000 textual added lines, existing 32 MiB combined patch bound and bounded native Git output/time. There are two tracked patch acquisitions and one bounded additional Git command series; this is not a filesystem memory/network sandbox. Unknown binary/invalid UTF-8/control-character data and unfamiliar diff, text, encoding or filter attributes become conservative opaque binary entries, never measured clean lines. UTF-8 textual hunk coordinates normalize CRLF and preserve terminal newline absence; empty files are added with no text hunk. No executable-bit staging semantics are asserted.

Inventory, source digests, attributes and tracked patch are rechecked. This detects ordinary changes during capture but is not an atomic filesystem snapshot or a guarantee against hostile concurrent modification. The receipt is explicit about this uncertainty. The downstream coverage gate still validates candidate hunk evidence, and opaque or unmeasured entries cannot establish a passing complete measurement.

The native Linux tests used self-authored Git fixtures for ignored/text/Unicode/empty/binary/forced-opaque input, separate stage/worktree/unstaged scope, candidate line measurement, protected-path/race/overlap rejection, and no index mutation. Native Windows/macOS remain unverified. The helper is source-only pending phase-three packaging/CLI integration and independent review.

## Future-only CLI integration

```sh
coverwhy-diff head.info --format lcov --git-root ./project \
  --git-mode working-tree --include-untracked --source-root ./project \
  --min-changed-coverage 90
```

The paired `coverwhy BASE HEAD` command accepts the same explicit flag.
For index-to-worktree evidence use `--git-mode unstaged`. For a coherent
merge-base-to-worktree net scope, use `--git-mode merge-base-working-tree`
with explicit `--git-base REF`. The option is
rejected for committed, merge-base, staged, merge-base-staged or saved-patch scopes; it cannot
be supplied by the typed config file. Default behavior still omits untracked
paths and makes affected changed-line/branch gates inconclusive.

Only nonignored untracked paths are eligible. Ordinary text is synthesized
as candidate additions, binary/attribute-opaque files stay opaque, and
private, linked, excessive, unstable or overlapping tracked/untracked
identities are rejected rather than silently ignored. Keep coverage report
artifacts outside the worktree or use an explicit intentional path selection.
The scope receipt reports the number of captured files, textual lines and
opaque files, with an aggregate snapshot SHA-256; it contains neither
untracked source bytes nor a per-path inventory. The measured patch SHA
includes those synthesized additions. Both receipts explicitly retain the
mutable/non-atomic scope and do not authenticate report-to-source provenance.
Missing report lines, missing source proof or opaque selected changes
cannot pass an explicit line/branch gate even at threshold zero.
Native annotations recheck candidate hunk coordinates; only fixed advisory
messages, no raw source, are written locally.
