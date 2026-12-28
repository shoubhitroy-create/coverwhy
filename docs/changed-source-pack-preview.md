# Review selected changed Python files together (source preview)

One practical local workflow: review selected source-file changes across two
**explicitly chosen, existing snapshots** using a fixed set of six already
supported source-review checks. You do not need to run six commands per file.
The pack does not run Python source or Git, discover files, create a checkout,
fetch repository content, or write any file. A result is advisory evidence,
not a compatibility judgement, test result or merge gate.

## Try the small reviewed synthetic example

From this trusted source checkout (these examples are source-only until
separately packaged):

```text
python -m coverwhy_changed_source_pack plan examples/changed-source-pack/base examples/changed-source-pack/head --paths0 examples/changed-source-pack/changed-paths.bin --local-view
```

The plan lists two anonymous file slots and their evidence states. Both
files are readable, and both pairs differ in bytes. It does not analyze the
AST yet. It displays a **private plan SHA-256** only because you asked for
`--local-view`. Keep that value and the path selection local. Replace
`COPY_PLAN_SHA_HERE` in the next command with that exact plan value, after
confirming the two roots and the intended same logical file paths:

```text
python -m coverwhy_changed_source_pack run examples/changed-source-pack/base examples/changed-source-pack/head --paths0 examples/changed-source-pack/changed-paths.bin --confirm-plan COPY_PLAN_SHA_HERE --confirm-scope
```

You should see selected changes in six checks across two file pairs:
parameter binding shape, default expressions, sync/async declarations,
duplicate literal dictionary keys, written test-selection markers and written
assertion sites. This fixture is deliberately small **synthetic source**. None
of its files has been executed, no tests have run, and no user project was
involved. `changed-paths.bin` is the actual native Git NUL path selection
from two controlled synthetic commits, generated with
`git diff --name-only --no-renames -z HEAD^ HEAD --`.

Use `--json` after either command for a structured result. Each supported
check contains the same existing source-review result schema, with its own
observed counts, ambiguity, source line references, and caveat. `file_slot`
is the one-based order of the explicit path selection. Default output does
not reveal a root, path, source text, identifier, token or individual hash.
The private combined token is displayed only in `plan --local-view`, never
in the review. Text shows at most three changed detail rows per check; JSON
retains up to 1,200 changed detail rows across the pack, with exact omitted
row counts (existing individual per-check row caps also apply).

## Select your actual saved evidence

Choose two **distinct local directories** whose source bytes you already
have from trusted before/after snapshots. Select at most sixteen exact
relative POSIX-style paths (`src/api.py`, not an absolute path or a pattern).
One simple option is repeat `--file`:

```text
python -m coverwhy_changed_source_pack plan BEFORE_ROOT AFTER_ROOT --file src/api.py --file tests/sample_tests.py --local-view
```

Or save the completed binary stdout from your own **trusted local** Git
selection, preserving final NUL and every byte. For example, after selecting
the corresponding commit identifiers yourself:

```text
git diff --name-only --no-renames -z OLD NEW --
```

Capture output byte-for-byte to a fresh file outside the repository. Do not
use a text-reencoded output or a partial producer run. Supply that saved
receipt with `--paths0`. The pack does not check that roots really contain
those Git revisions or that the path selection is complete. Select a bounded
subset explicitly if the result has more than sixteen paths. Use only
approved local files; private folders, protected names, links, hardlinks,
nonordinary files and traversal are refused. Paths must be valid UTF-8 and
unique without case or Unicode-normalization aliases. Non-`.py` selected
entries are explicitly unsupported and not opened. Python sources are limited
to 512 KiB per side per file (16 MiB maximum total) and the existing bounded
AST size/depth/parser limits. Source parse validity depends on the local
Python interpreter; unsupported syntax is not clean evidence.

Use the same `plan --local-view` and `run --confirm-plan ... --confirm-scope`
sequence as the example, repeating the same roots and selection verbatim.
The local token binds the order and selection mode, exact NUL receipt bytes
(if supplied), root pathname/actual opened directory identity, selected
readability states and bytes, check set/bounds and interpreter version.
A changed root, selected byte, path order or receipt mode must create a new
plan; a stale token is rejected before any AST review is output. Unselected
files are not discovered and their changes do not affect the token. An
identical-byte selected file replacement in the same root is allowed: the
token is not a filesystem-history or authentication guarantee. Reads are
anchored and individually checked; this is not an atomic snapshot of all
files, proof of mount provenance, or a claim about any live Git worktree.
The run reviews exactly the bytes freshly captured for token verification,
not files reopened after verification.

The user must confirm that same relative paths represent the intended
comparable files. Local filesystem lookup rules apply; actual spelling or
rename history is not independently reconstructed. No rename, new/deleted
file or module equivalence is inferred from unmatched paths. An unavailable
or unsupported file has no comparison rows. Valid readable pairs can still
produce observed changes beside incomplete/ambiguous files. The overall
`needs_evidence` state cannot be treated as clean. `observations_only` means
no changes were observed in the supported selected checks, not all checked
code is correct. Exit 0 delivers advisory output (including observed changes
or incomplete evidence); exit 2 rejects invalid input, missing required
scope confirmation or stale plan. No default failure gate is promised.

This is one grouped review workflow, not six new analysis engines. Native
Git selection and direct existing analyzer parity are covered by the local
regression suite. No independent adoption or native Windows/macOS assertion
is made by the local Linux tests.
