# Seven additional native source/evidence review decisions

Isolated additive source-only preview from the frozen shared input helper.
Not integrated into installed CoverWhy, editor, browser, first-wave
candidate or release. Seven distinct developer questions; no reason code,
format variant, option or test is another capability. All outputs are local
advisory JSON. Exit 0 means report produced (including review/uncertainty),
2 invalid/inaccessible/unsupported input. No repository discovery,
input-derived path access, Git operation, compiler invocation, source
import/execution, network, package installation, gate or automatic repair
is performed by the analyzer.

Explicit paths select ordinary nonprivate unlinked regular local files.
NUL records must remain byte-for-byte intact. Raw names, paths, source,
macro values, object IDs, compiler messages and symbols are never echoed.
Numeric observations and anonymous positions may still be private; review
before sharing. User scope attestation does not verify identity or
completeness. Two selected-file reads are not atomic. Without scope
attestation, compiler before/after pairing and change counts are null:
separate observed inventories are still reported, not cross-file identity.
JSON integers above 2^53-1 in absolute magnitude are decimal strings to
preserve exact aggregate line-count records.

| Route | Distinct decision | Supported evidence and limits |
|---|---|---|
| stash-layer-inventory | What recorded staged, unstaged and untracked path layers are contained in an existing saved stash, without applying it? | Native stash commit/parent receipt (two/three parents) and selected base→index, index→stash name-status and untracked parent tree records. Not independent binding, file-content or recovery guarantee. No rename inference. |
| remerge-resolution-review | Which paths differ between a saved final two-parent merge result and Git's reconstructed merge? | Native exact merge metadata and remerge numstat tied to listed object identity. Added/removed lines are patch records, not semantic changes or manual attribution. |
| local-import-contracts | Which explicitly written local imports no longer appear among selected modules or their direct lexical bindings? | Explicit Python sources, named modules/packages, local roots; absolute/relative imports, known direct bindings and explicit submodule candidates. External roots not inspected, parse/dynamic/star/namespace gaps unresolved. Not actual import resolution or missing-name proof. |
| effective-macro-drift | Did the compiler's reported effective preprocessor macros change, beyond command flags? | Saved GCC -dM -E one-declaration-per-line output. Exact private macro name/parameter/replacement comparison including builtins, no macro evaluation. |
| compiler-record-layout | Did actual compiler-reported named C struct size, member offsets or explicit alignment change? | GNU readelf --debug-dump=info --wide narrow simple named C struct DWARF subset. Explicit nested DIE child-list null terminators through the compilation unit root required; structurally incomplete receipts rejected. Bitfields, nested/complex/ambiguous records unverified; optional explicit alignment is not inferred. No type/ABI compatibility guarantee; explicit tree closure cannot prove a capture includes every compilation unit. |
| compiler-stack-usage | Which compiler-reported per-function stack estimate or allocation category changed? | Native GCC .su location/function records, exact static/dynamic/dynamic,bounded category. Not actual runtime stack, recursive/call-chain maximum or budget guarantee. Comparable byte delta only for same bounded kind under explicit scope. One-sided receipts not proof of removal. |
| compiler-vectorization-outcomes | Did recorded compiler vectorization categories change at comparable source locations? | Selected GCC -fopt-info-vec-all optimized/missed messages with known vectorization marker, note rows counted separately. Unrecognized/one-sided records uncertain. Exact caller-attested path/line/column mapping, no unique loop count, execution or performance proof. |

These differ from previous selected Git worktree/status/patch, source
declaration/architecture, supply compile-command flags, installed import
ownership, binary/linkage fingerprints, and profiler/runtime metric
checks. Macro results and compiler layout/stack/optimization observations
are not inferred from source syntax or flags. Static import binding absence
means not listed among selected declarations, not an actual import failure.

## Replay curated local examples

Run from the reviewed source checkout using Python >=3.9; no new runtime
dependencies required.

    python -m coverwhy_native_source_later stash-layer-inventory examples/native-source-later/stash-meta.bin examples/native-source-later/stash-index.bin examples/native-source-later/stash-working.bin examples/native-source-later/stash-untracked.bin --scope-attested

    python -m coverwhy_native_source_later remerge-resolution-review examples/native-source-later/merge-meta.bin examples/native-source-later/merge-remerge.bin --scope-attested

    python -m coverwhy_native_source_later local-import-contracts --package demo examples/native-source-later/demo-init.py --module demo.core examples/native-source-later/demo-core.py --module demo.client examples/native-source-later/demo-client.py --local-root demo --complete-local-inventory --scope-attested

    python -m coverwhy_native_source_later effective-macro-drift examples/native-source-later/macros-before.txt examples/native-source-later/macros-after.txt --scope-attested

    python -m coverwhy_native_source_later compiler-record-layout examples/native-source-later/layout-before.txt examples/native-source-later/layout-after.txt --scope-attested

    python -m coverwhy_native_source_later compiler-stack-usage examples/native-source-later/stack-before.txt examples/native-source-later/stack-after.txt --scope-attested

    python -m coverwhy_native_source_later compiler-vectorization-outcomes examples/native-source-later/vector-before.txt examples/native-source-later/vector-after.txt --scope-attested

The Git and compiler examples are actual saved local producer outputs
from disposable controlled repositories and C code on Linux. No target
executable was run. See examples/native-source-later/README.md for the
exact producer provenance. Native Windows/macOS, arbitrary Git/GCC/DWARF
dialects, C++ complex layout, packaging and real external adoption are
unverified. Clang unavailable; record-layout uses real GCC + GNU readelf
instead. Limits: native 4 MiB per file; explicit source 512 KiB per file,
32 files/4 MiB/200,000 AST nodes total; output detail cap 150. Shared output
limit measures UTF-8 projection, not arbitrary external encoding.
