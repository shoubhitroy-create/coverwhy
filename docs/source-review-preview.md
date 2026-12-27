# Offline source review (experimental, not published)

The separate source-only entrypoint compares explicitly supplied Python source
files or explicit saved Git metadata and patches, **never importing, evaluating, compiling for execution, or running selected code**.

```sh
python -m coverwhy_source_review parameter-contract examples/source-review/api-before.py examples/source-review/api-after.py --same-scope
python -m coverwhy_source_review annotation-drift examples/source-review/api-before.py examples/source-review/api-after.py --json --same-scope
```

The example files are synthetic, not evidence of an independent adopter. Python
source is parsed using the current interpreter's AST; unsupported syntax/encoding,
oversized files, ambiguous declarations and unsupported shapes are not treated
as successful checks. Read only explicitly named UTF-8 regular files (512 KiB
each, 60,000 AST nodes, depth 100). No symlink/hardlink/device, dynamic module
discovery, project execution, network, file mutation or default gate. Lexical
identities exist only within the two selected source files: aliases, dynamic
registration, conditional declarations and runtime behavior are not established.
Same scope is solely caller attestation. Output omits names/paths/source literals,
using local slots, line numbers, fixed categories and counts; review before sharing.
Run `python -m coverwhy_source_review --help` for supported workflows.

## Batch 1: source declarations

| Workflow | Developer question |
|---|---|
| callable-inventory | Which direct module/class callable declarations disappeared or appeared? |
| parameter-contract | Did declared parameter names, order, kinds, variadic shape or requiredness change? |
| default-drift | Did matched parameter default expression syntax change? (No runtime evaluation.) |
| annotation-drift | Did declared parameter or return type syntax change? |
| async-contract | Did a matched callable switch between sync and async? |
| generator-contract | Did a matched callable gain/lose own-body yield syntax? |
| descriptor-contract | Did direct method/property decorator markers change? |
| explicit-exports | Did a sole-target literal `__all__` declaration change? Observed aliasing is unresolved. |
| inheritance-declarations | Did a matched class change its declared base/keyword expressions? |
| dataclass-fields | Did directly annotated members of a syntactically marked dataclass change? |

These are distinct static observation tasks, not proofs of compatibility or
semantic equivalence. A missing record is not proof that code was removed.
Future integration: package provides `coverwhy_source_review.__main__.main(argv)`
and the fixed `SOURCE_WORKFLOWS` registry; no existing launcher, package, CI,
editor, release or browser changes are made in this branch.

## Batch 2: lexical maintenance observations

Use `examples/source-review/maintenance-before.py` and `maintenance-after.py`
with `--same-scope`, e.g. `literal-mutable-defaults`.

| Workflow | Intended review question |
|---|---|
| branch-structure | Did selected branch/Boolean/comprehension constructs change? |
| duplicate-declarations | Did direct declarations reuse a name in the same scope? |
| literal-mutable-defaults | Did literal mutable default expressions appear? |
| broad-exception-handlers | Did broad-name or bare handlers appear? |
| empty-exception-handlers | Did pass/ellipsis-only catch blocks appear? |
| finally-control-exits | Did return/raise/break/continue sites inside finally change? |
| duplicate-literal-keys | Did repeated primitive constant dictionary keys appear? |
| async-blocking-markers | Did direct known blocking calls under async declarations change? |
| module-executable-calls | Did direct top-level executable call statements/assignments change? |
| after-terminal-statements | Did statements after direct same-block terminal statements appear? |

These are bounded, syntax-specific review observations, not a generic linter,
whole-program resolver, proof of a bug, or claim about actual behavior. Broad
or duplicate declarations may be intentional. No code is executed.

## Batch 3: refactoring evidence

Try `exact-body-relocation` or `open-context-markers` using the bundled
synthetic `refactor-before.py` and `refactor-after.py` files.

| Workflow | Intended source review question |
|---|---|
| exact-body-relocation | Did a unique substantial exact AST body acquire another declared lexical identity? |
| literal-mutable-class-state | Did direct class-body mutable literal initializers appear or change? |
| raise-target-drift | Did explicitly written named raise targets or bare re-raises change? |
| open-context-markers | Did direct open spellings move into an immediate with context? |
| instance-write-sites | Did direct class-method self-attribute assignment sites change? |
| scope-declaration-drift | Did explicit global/nonlocal declarations change? |
| source-docstrings | Did private literal declaration docstrings appear, disappear or differ? |
| comment-debt-markers | Did fixed TODO/FIXME/HACK/XXX tokenized comment mentions change? |
| import-binding-collisions | Did direct import declarations bind one name to different targets? |
| local-call-shapes | Did argument shapes of direct calls to locally declared spellings change? |

Lexical evidence does not establish semantic equivalence, an actual move,
runtime exception types, file closure, object attributes, import resolution,
or call binding compatibility. Names and literal source are private.

## Batch 4: saved native Git metadata (no Git commands by analyzer)

You deliberately save local metadata with your trusted Git; the analyzer never
opens a repository, reads refs/index or runs Git. Pick a new file for each
export; don't overwrite existing work. NUL-delimited data must be preserved
byte-for-byte (shell redirection that changes encoding is unsuitable).

* Status inputs: `git status --porcelain=v2 -z --branch --untracked-files=all`
* Worktree inputs: `git worktree list --porcelain -z`
* Index markers: `git ls-files -v -z`
* Tracked ignored list: `git ls-files --cached --ignored --exclude-standard -z`

```sh
python -m coverwhy_source_review staging-divergence examples/source-review/status-before.bin examples/source-review/status-after.bin --same-scope
```

The checked-in status bytes are synthetic declared fixture records; regression
tests also replay native Git exports from a disposable locally generated checkout.

| Workflow | Distinct developer question |
|---|---|
| staging-divergence | Which tracked paths show both staged and unstaged records? |
| untracked-work | Which recorded untracked paths appeared/disappeared? |
| unmerged-worktree | Which paths have new/changed unmerged status records? |
| pending-renames | Which saved working-index rename/copy records changed? |
| branch-tracking | Did recorded ahead/behind, detached/unborn or upstream linkage change? |
| submodule-worktree | Did recorded submodule commit/content/untracked flags change? |
| worktree-availability | Which recorded worktrees became locked or prunable? |
| branch-occupancy | Did recorded checked-out branch-to-worktree assignments change? |
| hidden-index-flags | Which skip-worktree/assume-unchanged markers changed? |
| tracked-ignored-files | Which tracked paths appeared/disappeared in the ignored-path export? |

No path, ref, object hash or lock reason is rendered. Saved status is not
current status; an empty export does not prove a clean worktree. Explicitly
compare captures of the same intended repository and command settings.

## Batch 5: source-level test intent (not JUnit outcomes)

Try `test-parametrized-inputs` or `fixture-lifetime-markers` using the
synthetic `test-before.py` / `test-after.py` files. These names are selected
source fixtures, not real executable tests.

| Workflow | Developer question |
|---|---|
| local-fixture-dependency-cycles | Did explicit same-module fixture parameter dependency cycles change? |
| test-selection-markers | Did written skip, skip-if, skip-unless or expected-failure markers change? |
| test-parametrized-inputs | Did literal-container parametrize input declarations change? |
| fixture-lifetime-markers | Did explicit fixture lifetime scope/autouse declaration change? |
| test-fixture-markers | Did explicit usefixtures attachment names change? |
| test-assertion-sites | Did bare/recognized self-assertion sites change? |
| test-exception-expectations | Did written expected exception or message pattern change? |
| test-warning-expectations | Did written expected warning or message pattern change? |
| test-mock-targets | Did recognized written mock patch targets change? |
| test-warning-filters | Did written literal warning filters change? |

Conventions and literal marker spellings are limited observations. No pytest,
unittest, fixtures, regexes, mocks, imports or user code are executed. Test
collection, actual behavior, scope and outcomes remain unverified.

## Batch 6: written runtime-boundary markers

Try `timeout-arguments` with `boundary-before.py` and `boundary-after.py`.
The code is synthetic *input*, never executed or imported. Qualified literal
spellings are not proof of runtime name binding.

| Workflow | Intended source review question |
|---|---|
| logging-level-sites | Did written logging level sites change? |
| exception-cause-syntax | Did written raise-cause syntax change? |
| deprecation-warning-sites | Did written deprecation warning/stacklevel expressions change? |
| timeout-arguments | Did recognized explicit timeout arguments change? |
| subprocess-shell-keyword | Did written shell keyword markers change? |
| temporary-cleanup-markers | Did written temporary-file cleanup keyword settings change? |
| text-file-encoding | Did written text-mode open encoding settings change? |
| file-access-mode | Did written file access mode markers change? |
| json-emitter-options | Did explicitly written JSON serialization options change? |
| datetime-timezone-markers | Did written datetime timezone argument markers change? |

These are distinct source-level observations, not live runtime telemetry or
security guarantees. Dynamic argument expansion is unresolved; literal values,
command contents, source paths, and log text are withheld.

## Batch 7: class/data-model declaration contracts

Use `models-before.py` and `models-after.py`, synthetic nonexecuted inputs.

| Workflow | Intended review question |
|---|---|
| enum-member-declarations | Did written enum member assignments change? |
| typed-dictionary-contract | Did written TypedDict field requirement/annotation declarations change? |
| namedtuple-layout | Did ordered NamedTuple field declaration layout change? |
| slot-declarations | Did literal class slots name set change? |
| pattern-match-layout | Did literal __match_args__ positional order change? |
| abstract-method-markers | Did written abstract method markers change? |
| property-accessors | Did written property getter/setter/deleter presence change? |
| overload-sets | Did ordered written overload sets or concrete implementation presence change? |
| equality-hash-contract | Did direct equality/hash declaration shape change? |
| context-protocol-pairs | Did direct sync/async context manager method pairs change? |

All contracts are source declaration evidence only. No class is constructed,
imports or decorators executed, generated members inferred, or actual type
checker/runtime compatibility certified. Dynamic shapes are limited evidence.

## Batch 8: saved index, attribute and history evidence

Use `index-before.bin` and `index-after.bin`, synthetic saved index records,
with `index-object-records`. The tests also replay actual native Git stage,
EOL and local settings exports from a disposable repository.

| Workflow | Exact intended saved export | Developer question |
|---|---|---|
| index-object-records | git ls-files --stage -z | Did recorded stage-zero object identity/mode change? |
| cherry-patch-equivalence | git cherry &lt;upstream&gt; &lt;head&gt; (without -v) | Did Git's recorded upstream patch-equivalence markers change? |
| resolve-undo-records | git ls-files --resolve-undo -z | Did recorded resolved-conflict undo stages change? |
| index-worktree-eol | git ls-files --eol -z | Did recorded index/worktree EOL classification change? |
| git-attribute-drivers | git check-attr -z --stdin --all | Did selected filter/merge/diff/encoding/export attrs change? |
| ignore-rule-provenance | git check-ignore -v -n -z --stdin | Did recorded rule identity/negation change for selected paths? |
| sparse-selection-records | git sparse-checkout list | Did written selection list records change? |
| tag-reference-targets | git show-ref --tags -d | Did tag pointer/peeled reference records change? |
| reflog-recorded-sequence | git reflog show --format=%H | Did recorded ref update object sequence change? |
| git-local-settings | selected local NUL-delimited Git config | Did selected written Git behavior settings change? |

For local settings use this deliberately restricted export (never export all
configuration, credential helpers or remote URLs):

```sh
git config --local --null --get-regexp '^(core\.(autocrlf|eol|ignorecase|filemode|safecrlf)|merge\.renormalize)$'
```

Choose your intended path sets/ref explicitly for commands that need them.
No tag signature/object contents, actual EOL bytes, ignore-rule matching,
reflog recoverability, effective config, or actual repository state is inferred.
No Git execution, prune, checkout, reset, fetching or writes by this analyzer.

## Batch 9: recorded patch-content review

Try the synthetic and deliberately small `patch-before.patch` /
`patch-after.patch` with `patch-parallel-edit-overlap` and **the same-base**
caller attestation. Existing CoverWhy patch parsing is reused for validation;
these new tasks inspect supported hunk content/old coordinates rather than
duplicating its file counts, modes, binary handling or hunk counts.

| Workflow | Distinct review question |
|---|---|
| patch-conflict-markers | Did added conflict-marker-shaped text lines change? |
| patch-trailing-whitespace | Did added trailing whitespace lines change? |
| patch-eof-markers | Did explicit no-final-newline marker evidence change? |
| patch-exact-readded-lines | Did unique substantial removed-and-readded exact text observations change? |
| patch-indentation-edits | Did unique leading-indentation-only edit candidates change? |
| patch-shebang-edits | Did recorded first-line interpreter-marker edits change? |
| patch-python-encoding-cookie | Did recorded first-two-line Python encoding-cookie edits change? |
| patch-spdx-notice-edits | Did recorded source SPDX notice marker edits change? |
| patch-parallel-edit-overlap | Do deliberately same-base paired patches share old deletion coordinates or insertion anchors? |
| patch-base-context-disagreement | Do deliberately same-base paired patches disagree on old text at shared coordinates? |

No content/name/hash is printed. Only bounded coordinate and count evidence is
shown. These are patch-record observations: movement, actual conflict, same
base identity, semantic equivalence, valid toolchain or licensing are not
established. No patch is applied. Existing validated parser limitations still
apply and binary sections are not inspected for text.

## Batch 10: saved commit-history metadata

Save this deliberately restricted native export for your chosen revisions.
It omits author identities and full messages, but **subject text is private
input** and remains withheld in all output. No command executes inside the
analyzer.

```sh
git log -z --format='%H%x00%T%x00%P%x00%ct%x00%at%x00%s'
python -m coverwhy_source_review autosquash-markers examples/source-review/history-before.bin examples/source-review/history-after.bin --same-scope
```

The two bundled log exports are synthetic declaration fixtures; real native
Git exports from a disposable controlled repository are also verified in tests.

| Workflow | Developer question |
|---|---|
| merge-parent-records | Which recorded multiple-parent commit records changed? |
| selected-parent-gaps | Which declared parent links fall outside the selected capture? |
| same-tree-first-parent | Which selected records have a same-tree first-parent record? |
| separate-tree-observations | Which exact same-tree observations occur in separate selected same-tree groups? |
| parent-timestamp-anomalies | Do recorded child committer timestamps precede recorded parents? |
| authored-committed-gap | Did written author/committer timestamp gap observations change? |
| autosquash-markers | Did written fixup!/squash!/amend! subject markers change? |
| selected-history-tips | Which selected records have no selected child? |
| selected-history-components | Did selected parent-connectivity groups change? |
| commit-metadata-disagreement | Do paired saved logs disagree on metadata of a common recorded object ID? |

Explicit saved metadata may be selective, shallow, incomplete or fabricated.
No object hashes are authenticated, no repository/ref state is verified,
no actual time, authorship, rebase/revert, or merge intent is inferred.
No actual checkout, history rewrite, autosquash or other mutation happens.

## Integration contract

The fixed [machine-readable catalog](source-review-workflows.json) describes all 100 experimental workflow commands and their limited inputs. It is a developer task inventory, not a claim of universal platform validation or demonstrated independent adoption. All analysis remains advisory (0 for a produced report, 2 for unsupported/malformed input). The pair-specific patch and history routes use the same explicit scope requirement. These are isolated source-only additions, not part of production or a published package.
