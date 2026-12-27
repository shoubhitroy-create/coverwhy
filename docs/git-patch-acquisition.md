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
semantics apply. Working-tree/unstaged capture refuses configured filter drivers, and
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
