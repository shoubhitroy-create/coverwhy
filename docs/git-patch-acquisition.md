# Local Git patch acquisition (private integration capability)

The new `coverwhy_git_diff.acquire_git_diff` helper obtains an explicit local Git patch
without requiring a manually saved patch file. CLI wiring and installed packaging are
separate integration steps; this document does not claim an installed flag yet.

Supply the exact root of a trusted existing Git worktree. Select only one mode:

| Mode | Before | After |
|---|---|---|
| committed | explicit local commit/ref | explicit local commit/ref |
| merge-base | unique merge base of the two explicitly supplied commits | explicit candidate commit |
| staged | explicit base commit or HEAD | index |
| working-tree | explicit base commit or HEAD | tracked worktree (staged and unstaged) |
| unstaged | index | tracked worktree |

Literal local refs, HEAD and unambiguous commit object IDs are accepted.
Revision expressions, paths or flags are not accepted as refs. All accepted references
are resolved to full commit IDs before running the diff. No remote fetch is performed;
partial/promisor repositories are refused. Default Git patch prefixes, three lines of
context, no rename/copy compression, no external diff, no text conversion and no pager
are used. Introduced copied or renamed paths therefore contain all added text instead of
depending on hidden unchanged copy segments.

The helper returns the exact UTF-8 patch, its SHA-256 digest, the selected mode and
actual immutable endpoints where they exist. Mutable index and worktree endpoints have
no invented commit ID. It reports whether nonignored untracked paths were omitted from
worktree/unstaged mode. Untracked/ignored files are never included, and nested submodule
worktree content is not inspected; a tracked submodule pointer remains visible. This is
not an atomic snapshot of a mutable worktree.

The caller must not equate an acquired patch with coverage-report provenance:
`report_provenance_verified` is always false. A saved report and patch may correspond to
different revisions. Explicit downstream source-root verification is still needed, and
strict coverage gates must not silently pass unknown or untracked scope. If Git cannot
produce complete bounded UTF-8 output, the helper errors rather than returns a partial patch.

The implementation uses an argument vector, no shell, a restricted Git environment,
disabled optional locks, no Git protocol transports, bounded output (32 MiB patch,
1 MiB metadata, 64 KiB stderr), and a 30-second acquisition deadline. An explicitly
selected trusted repository's normal Git object/attribute and local configuration
semantics apply. For worktree comparisons only, the two built-in effective text
conversion values (`core.autocrlf` and `core.eol`) are read from ordinary Git
configuration through bounded read-only queries and passed as validated literal
values to the isolated Git process. This preserves normal Windows LF-index/CRLF-
worktree behavior, without blanket CR or whitespace suppression. Other ambient
system/global configuration and arbitrary executable drivers are not inherited;
use an explicitly saved patch if custom global attributes or filters define your
intended scope. Working-tree/unstaged capture refuses configured local filter drivers, and
all mutable modes refuse unmerged index entries. The helper does not edit the worktree,
index, commits, refs or Git configuration.

## CLI

Use the same two saved reports as before; only the patch source changes:

```sh
coverwhy base.info head.info --format lcov --git-root ./project \
  --git-mode committed --git-base main --git-head HEAD \
  --source-root ./project --min-changed-coverage 90
```

Both refs are resolved to local immutable commit IDs. Select `merge-base` to
compare from their unique common ancestor. Select `staged` (index vs base),
`working-tree` (tracked worktree vs base, including staged edits), or
`unstaged` (tracked worktree vs index) explicitly; staged/worktree default
base is HEAD, unstaged takes no refs. No network fetching, untracked content,
or submodule worktree expansion. The JSON `git_patch` receipt includes exact
patch SHA-256, mode and resolved refs. It explicitly does **not** verify that
the supplied reports correspond to those refs. Source checks still compare
the supplied `--source-root` to the candidate patch; no implicit source root
is chosen from the Git checkout. Mutable modes are not atomic snapshots.
Any untracked paths omitted in a tracked worktree comparison make explicit
changed-line and changed-branch gates inconclusive, even at threshold zero.

`--git-root` and `--diff` are mutually exclusive. Place an optional
`--html` output outside the selected Git root. See
[changed-path selection](diff-scope-selection.md) for filtering and the
narrow no-applicable policy.

## Future-only coherent mutable net scopes

Existing staged and working-tree modes already accept an explicit base-tip
ref: staged compares the chosen commit to the current index, and
working-tree compares that commit to the tracked working tree (including
staged changes). When no base is supplied, both default to local HEAD.

For a pull request with divergent target and candidate histories, choose
the common-ancestor comparison explicitly:

```sh
coverwhy-diff head.info --format lcov --git-root ./project \
  --git-mode merge-base-working-tree --git-base main \
  --source-root ./project --min-changed-coverage 90
```

`merge-base-staged` compares that unique merge base to the current index;
`merge-base-working-tree` compares it to the current tracked worktree.
Both require a literal local base ref and use current local HEAD solely to
select the unique common ancestor. They do not accept a head ref. The
receipt records the requested base commit, selected merge-base commit and
the comparison HEAD commit separately. Candidate head_commit remains null
because the endpoint is mutable. The command rechecks current HEAD after
patch capture; no atomic worktree/index snapshot or producer-to-source
provenance is asserted. Supply candidate source matching the selected
endpoint: a staged gate may require a separately prepared exact index
source tree when the working tree contains unstaged edits.

These are coherent **net** comparisons, not a union of separately numbered
committed, staged and unstaged patches. A change reverted before the selected
endpoint is absent from the net patch. An independent "committed plus
unstaged but not staged" combination would require a defined virtual
snapshot and is not implemented. The explicit index and working-tree modes
cover common PR review without mixing line coordinates from different
trees. Hidden-index, unmerged, configured-filter, local-ref and bounded
acquisition protections remain. For merge-base-working-tree, explicit
`--include-untracked` can capture eligible nonignored files; default
untracked omission remains inconclusive for changed coverage gates.
Immutable no-applicable policy and full branch-shard revision receipts
are not authorized for these mutable modes.

## Explicit immutable rename detection (preview)

The default remains full-destination additions for newly introduced paths.
For a committed pull request whose existing file moved, opt into Git's
bounded rename-only comparison rather than charging unchanged lines in the
destination against the changed-line threshold:

```sh
coverwhy-diff head.json --format coverage-py --git-root ./project \
  --git-mode merge-base --git-base main --git-head HEAD \
  --source-root ./project --detect-renames --min-changed-coverage 90
```

The paired `coverwhy` Git-patch route also exposes the explicit option.
Rename detection is fixed at Git's 50% similarity, with a 1,000 rename
comparison limit and the existing acquisition time/output bounds. No copy
or break-rewrite detection is requested; Git warnings fail closed.
The option requires immutable committed or merge-base mode and an explicit
source root; it is not accepted for saved or mutable patches or untracked
capture. A saved genuine rename patch may still be supplied without this
option under the existing saved-patch contract.

Every selected renamed destination must be a safely read regular UTF-8
file with exact candidate Git blob bytes. Both endpoints must be pinned
regular text blobs; the old path must disappear and the new path be
introduced. Pure renames must have identical old/new blob identities.
Source proof rejects binary, link, stale, ambiguous, normalized-alias,
or oversized inputs (256 selected renames, 8 MiB per blob, 64 MiB aggregate,
bounded local Git lookup time). Source is rechecked before output; this is
not an atomic filesystem snapshot. Changed-path filters select the
destination. Receipts include `rename_detection` and
`rename_sources_verified` only for this explicit mode. No report-to-revision
provenance is inferred.

In the candidate-only line gate, a proved pure rename with no other
candidate additions may be explicitly classified as `not_applicable` using
`--allow-no-applicable`, never 100% or a passing numeric measurement.
Default strict zero-measurement rejection and all other gate controls
remain unchanged.
