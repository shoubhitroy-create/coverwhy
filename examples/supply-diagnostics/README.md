# Additional source-only supply/build evidence diagnostics

All examples here are deliberately synthetic and save caller-normalized explicit
observations. No package manager, compiler, source command, service or registry
is executed by the analyzers. They emit fixed category/count evidence and
one-based source record references, never raw identities, version strings,
digests, URLs, filenames, commands or contents. Results are advisory, not a
resolver, security assurance, release gate, licensing decision or proof that
a supplied producer observation is accurate. Explicit completeness and scope
are caller assertions; incomplete evidence is retained as uncertainty.

## 01–10. Resolution constraint review
```sh
python -B -m coverwhy_supply_diagnostics constraints examples/supply-diagnostics/constraints.json --json
```
The exact JSON fixture documents the supported schema. Contexts separately
declare selected package slots, explicit normalized inclusive/exclusive numeric
major.minor.patch release intervals, requested source and feature IDs, supplied
candidate version catalogs with completeness assertions, peer-equivalence groups,
mutually forbidden slot pairs, and selected slots expected in lockstep across
named contexts. The explicit numeric version domain is components 0..999999;
noncanonical and prerelease forms reject. It does not parse PEP440, npm ranges,
markers, aliases, or resolve dependencies; the caller must normalize known
requirements truthfully first.

Ten distinct questions: selected version violates declared interval, shared slot
requirements have empty intersection, complete supplied catalog contains no
admissible version despite nonempty interval, selected version is absent from
complete catalog, selected package identity differs from requested identity,
selected source conflicts with explicitly required source, requested features are
absent from known selected feature set, explicit peer selections disagree,
forbidden co-install slot pair appears together, explicit cross-context lockstep
selections disagree. A package identity mismatch is not a version comparison.
Partial catalogs and unknown features/source are inconclusive, not defects
inferred from absence. This is not the existing lock-diff/graph import command.

## 11–20. Installed environment ownership
```sh
python -B -m coverwhy_supply_diagnostics ownership examples/supply-diagnostics/ownership.json --json
```
Explicit saved root order, complete-file and provider inventory assertions,
distribution file digest claims, observed file digests, declared exact import
providers and script targets. Identity is case-sensitive logical path within
each root; never queries a filesystem, Python import machinery or PATH. A root
is one caller-defined installation location. Distinct namespace-only claims
are not treated as concrete module collisions. This does not resolve nested
Python package semantics; only the explicitly recorded exact import names.

Ten separate questions: shared installed file ownership, contradictory owner
digest claims, owned file missing from complete observed inventory, changed
observed installed bytes, observed file with no owner in complete inventory,
concrete import-provider collision in same root, earlier concrete provider
than explicitly expected distribution, colliding installed script names,
declared script target with no concrete provider in complete saved data,
first recorded concrete script-target provider differs from explicit contract.
Partial scopes and unavailable hashes are separately inconclusive. All input
files are already prepared by caller; no automatic package enumeration or
runtime import. The example combines deliberate synthetic conflicts.

## 21–30. C/C++ compilation database review
```sh
python -B -m coverwhy_supply_diagnostics compile-db examples/supply-diagnostics/compile-db.json --json
```
The two arrays use the official [Clang JSON Compilation Database
specification](https://clang.llvm.org/docs/JSONCompilationDatabase.html).
Our wrapper adds explicit comparable-context/completeness declarations.
The analyzer supports argument arrays for common direct GCC/Clang executable
spellings; no replay, shell-string parsing, rsp expansion, compiler invocation
or argument evaluation. Response files, opaque forwarding and unknown
compiler wrappers are inconclusive; unsupported relative/Windows working
directories reject rather than normalize into false identities. The example is
synthetic; Clang/CMake were unavailable here. File/output/include paths use
lexical absolute POSIX identities only, not symlink resolution or file reads.

Ten independent build questions: translation-unit scope drift; distinct
translation units claim same recorded output; compiler invocation spelling
changes; language mode/standard flag changes; ordered include-search changes;
macro definition/undefinition changes; forced header/PCH inputs change;
optimization/debug profile changes; sanitizer instrumentation flag changes;
target/architecture/SDK flag changes. These are separately observed flag
classes, not claims about effective compiler settings or consequences.
Pair by exact file/output identity, refuse ambiguous multiple configurations,
and require comparable declared context; known literal flag sequences only.
Unrecognized flags remain unsupported, no inference of unchanged effective
settings. This is distinct from general command stdout/exit or Ninja log
timing comparisons.

## 31–40. Saved native linkage and ABI contract review
```sh
python -B -m coverwhy_supply_diagnostics linkage examples/supply-diagnostics/linkage.json --json
```
Supply explicit baseline/candidate library inventories, recorded identities and
architecture labels, visible/binding/version/fingerprint export records, consumer
requirements pointing to a declared provider ID, and an optional collection of
explicit exclusive-link groups. Fingerprints are opaque SHA-256 values from a
caller-attested equivalent ABI-signature producer, not hashes computed from
binary files or symbol names. The source-only example is synthetic, not output
of nm, objdump or an ABI checker. No loader/linker/ELF/PE semantics are inferred;
the consumer requirement is a declared local contract and the provider scope
is explicit; do not use this as substitute for native linker or ABI tests.

Ten questions: required library absent from complete selected bundle, selected
library identity conflicts with requirement, architecture conflicts, required
visible symbol absent, required strong symbol only weak, required recorded
symbol version differs, expected ABI fingerprint differs, previously visible
export no longer recorded visible in comparable complete same-identity library,
common public export's ABI fingerprint changes, competing strong exports in an
explicit exclusive group. These are facts or contract mismatches, not actual
runtime linkage failure, compatibility guarantee or automatic release gate.
Unknown signatures, bindings and incomplete contexts remain inconclusive.

## 41–50. Multi-artifact release bundle review
```sh
python -B -m coverwhy_supply_diagnostics release-bundle examples/supply-diagnostics/release-bundle.json --json
```
The explicit release cohort defines intended package/version/revision, one
record per planned variant, expected artifact kind, selected exact tags,
optional trusted checksum, and optional groups that must carry distinct byte
digests or identical metadata fingerprints. Actual artifact observations are
saved facts provided by caller. No artifact opens, tag matching algorithm,
archive evaluation, registry access, signature verification or publication.

Ten distinct questions: missing variant from complete bundle; unplanned
variant; multiple records for planned single variant; package/version cohort
mismatch; kind mismatch; absent specifically required recorded tags; source
revision mismatch; expected checksum mismatch; identical recorded bytes
against explicit distinct-variant contract; differing metadata fingerprints
against explicit shared-metadata contract. No digest equality is presumed
across platforms without the explicit contract. Unknown or ambiguous records
and partial observed sets are inconclusive where absence claims would depend
on completeness. Single-package archive byte inventory checking remains the
existing separately supported command; this command checks saved facts across
an explicitly planned release set.

## 51–60. Saved in-toto/SLSA provenance expectation review
```sh
python -B -m coverwhy_supply_diagnostics provenance examples/supply-diagnostics/provenance.json --json
```
The statement fields follow the [in-toto Statement v1](https://github.com/in-toto/attestation/blob/main/spec/v1/statement.md)
and [SLSA v1.2 Build Provenance](https://slsa.dev/spec/v1.2/build-provenance)
specifications: exact major type/predicate URI, subject descriptors, build
definition, run metadata and builder dependency descriptors. The wrapper's
contract explicitly chooses meaningful subject names and dependency URIs,
SHA-256 or full gitCommit digests, allowed builder IDs, build type, exact
external parameter object, expected invocation and maximum duration for
the documented UTC whole-second timestamp subset. The JSON fixture is
fictional. Unknown statement fields are uninterpreted, missing/ambiguous
observations are not validated. Parameter objects support this package's
strict integer/string/boolean/null/list/object JSON subset (floats reject).
No DSSE parsing, cryptographic authentication, certificate verification,
external URI retrieval, claimed SLSA level or proven artifact provenance.

Ten questions: intended named subject not unambiguously recorded; subject
digest disagreement; recorded builder outside explicit allowlist; build type
mismatch; external parameter object changes; expected material URI not
unambiguously recorded; recorded material digest mismatch; explicit builder
dependency evidence missing/conflicting; run invocation identity mismatch;
recorded duration exceeds caller contract. The descriptor list is not
asserted complete: an absent URI means not recorded as expected, not that
the actual build failed to include it. No report establishes that the
recorded builder, run or statement is authentic.

## 61–70. Offline Python wheelhouse/target review
```sh
python -B -m coverwhy_supply_diagnostics wheelhouse examples/supply-diagnostics/wheelhouse.json --json
```
Uses the official [wheel filename grammar](https://packaging.python.org/en/latest/specifications/binary-distribution-format/)
and [platform compatibility tags](https://packaging.python.org/en/latest/specifications/platform-compatibility-tags/).
Save filenames and metadata facts from trusted package inspection, and exact
ordered uncompressed accepted tag lists from the target interpreter/tool.
Compressed wheel filename tags expand to a bounded Cartesian product; name
normalization follows ordinary distribution separator/case normalization.
Versions are otherwise exact opaque spellings, not PEP440-equivalence claims.
Requires-Python handles comma-separated basic numeric release comparisons
>=, >, <=, < and == (numeric components padded to three positions); other
specifiers are inconclusive, with an explicit empty value meaning no
restriction and null meaning unknown. Dependencies must already be normalized
exact package/version requests for the selected target; no marker/extra
resolution. No reading wheel bytes, invoking pip, computing interpreter tags,
downloading or installing packages.

Ten distinct questions: no matching wheel filename tag in complete candidate
wheelhouse; otherwise tag-compatible wheel is excluded by supported Python
constraint; filename tag set differs from recorded WHEEL metadata; normalized
filename package/exact version spelling differs from recorded package metadata;
wheel matches no declared target environment; multiple eligible wheels tie on
best supplied tag rank (not a claim pip would choose the wrong one); wheel-only
target has only recorded source fallback; prior target wheel coverage no longer
observed; previous compatible universal-tag wheel absent but specific wheel
remains; exact direct dependency of compatible candidate wheel unavailable in
complete supplied set under target policy. Unknown metadata, unsupported
specifier and partial inventories abstain from absence/coverage-loss claims.
The example intentionally mixes synthetic package records, not actual install
success or independent usage.

The maintainer's actual locally built CoverWhy wheel metadata/filename and the
Linux CPython 3.12 interpreter's 1,122 accepted tags from the installed
`packaging.tags.sys_tags()` producer were also tested outside the analyzer:
identical baseline/candidate evidence yielded no findings. Target tag lists
are bounded at 4,096 entries; larger lists reject, not silently truncate.

## 71–80. License choice and notice-evidence review
```sh
python -B -m coverwhy_supply_diagnostics notices examples/supply-diagnostics/notices.json --json
```
Uses a bounded literal subset of the official [SPDX expression
grammar](https://spdx.github.io/spdx-spec/v2.3.1/SPDX-license-expressions/):
case-insensitive ID strings, uppercase AND/OR/WITH, parentheses, explicit
license-reference tokens. Operator precedence and AND/OR choice-set expansion
are supported; unknown/unsupported expressions (including unary +) are
inconclusive and bounded against exponential expansion. No registry
of current license IDs is queried or asserted, no interpretation of legal
license terms, exception effect, obligations, compatibility or compliance is
made. The caller must explicitly provide literal allowed and blocked terms
(including a combined license WITH exception if intended), chosen terms,
required notices and expected fingerprints, explicitly required source-offer
evidence and artifact-bound prior review fingerprints. The analyzer never
reads notice texts or actual licenses. Synthetic examples are not legal advice.

Ten useful questions: all recorded expression branches contain a blocked
literal policy term; no fully allowed branch established (inconclusive);
selected term set is not a recorded branch; valid selected branch contains
blocked term despite another option; declared/concluded have no identical
enumerated choice set (not legal incompatibility); explicitly required notice
missing from complete notice observations; mapped notice belongs to different
component; notice digest differs from explicit reference; explicitly required
source-offer record reported absent; current artifact digest differs from
artifact bound to prior recorded review. This is not the prior SBOM exact-ID
inventory/diff feature.

## 81–90. Ordered build access receipt review
```sh
python -B -m coverwhy_supply_diagnostics build-access examples/supply-diagnostics/build-access.json --json
```
Provide an already-saved caller-normalized event receipt with distinct,
strictly increasing observation sequence numbers, exact action/file logical
IDs, root labels, read/write category, optional observed bytes digest; explicit
action input/output lists and required reads/writes, allowlisted root labels,
and per-file fresh-generated/protected/exclusive-writer declarations. This
synthetic example demonstrates actual recorded access reasoning rather than
a tool for tracing system calls. No code executes, filesystem is not scanned,
root labels are not paths, and no build hermeticity or correctness is proven
by lack of findings. Only the explicit selected receipt and policy is checked.

Ten practical review questions: undeclared observed input read; undeclared
observed output write; read outside explicit root policy; write outside
explicit root policy; protected input written; explicitly fresh-generated
file read before recorded prior write under complete trace; observed read
digest differs from latest recorded prior write digest under complete trace;
explicit exclusive-writer file has multiple observed writers; required read
absent from complete completed-action receipt; required write absent from
complete completed-action receipt. Missing events or unknown digests with
partial evidence do not yield a causal or filesystem claim. This is distinct
from prior static build graph and Ninja log/cache timing or producer/consumer
pipeline summary: explicit ordered access observation is required.

## 91–100. Saved Python package index/mirror metadata consistency
```sh
python -B -m coverwhy_supply_diagnostics index-mirror examples/supply-diagnostics/index-mirror.json --json
```
Wrapper contains already-saved [Simple Repository JSON project-detail
responses](https://packaging.python.org/en/latest/specifications/simple-repository-api/)
from API 1.0–1.4, normalized project identities and caller-attested equivalent
capture scope/completeness. It never requests an index or artifact, follows
a URL, parses installer versions, authenticates hashes or determines safe
downloads. Exact filename identities only; unknown JSON fields are ignored,
required hashes object may be empty, missing optional metadata is not false.
Yanked bool/nonempty reason strings map to recorded state, reasons withheld.
Core-metadata takes precedence with legacy dist-info-metadata fallback;
contradictory simultaneous alias evidence remains inconclusive. API 1.4
top-level project status uses the documented [status marker
specification](https://peps.python.org/pep-0792/) and absent status defaults
to active only when 1.4 supported. Unsupported/ambiguous status withheld.
Saved API 1.3 provenance pointers are merely recorded presence, not signatures.

Ten developer questions: asymmetric exact file inventory between complete
primary/mirror snapshots, recorded SHA-256 differs for same filename,
recorded Requires-Python declaration differs, byte-size differs, provenance
pointer presence differs, yanked state differs, metadata sidecar availability
differs, sidecar SHA-256 differs, declared version set differs (no ordering
inference), recorded project status markers differ. The example is synthetic
and does not assert current official index/mirror status or safety. No network
call was needed to operate this source-only diagnostic.

## Integration boundary and validation

The source-only registry contains ten coherent commands and
[CAPABILITIES.json](CAPABILITIES.json) records the 100 proposed problem-level
diagnostic questions with their exact finding codes, examples and counterpart
tests. This is a conservative engineering inventory of implemented checks,
not a claim of 100 unrelated applications. Findings from different evidence
types may address adjacent aspects of a larger developer problem. There are
no new stable public commands, runtime dependencies, release version, browser,
editor, packaging or CI workflow changes in this lane. The parent integrator
must explicitly choose the support tier and review any future route or
packaging additions. Reports only consume bounded explicitly selected files,
reject unsupported JSON types/limits, and use the existing shared stdout
quarantine for a closed output reader. Nonpipe output errors remain failure.
No finding is never a pass; declared scope is not independently proven.

A real GCC 14.2 driver-only `-###` check verified the joined operand forms
`-isystem`, `-iquote`, `-idirafter`, `-include`, `-imacros`, and
`-isysroot` and separate `--sysroot`. The analyzer normalizes those
verified joined/separate literal spellings to equivalent private flag
records. Changed operand paths produce the relevant include/forced-input/
SDK observation. Unsupported joined PCH variants, ambiguous leading-hyphen
operands and sysroot-relative substitutions abstain rather than appearing
unchanged. The analyzer itself never invokes the compiler.
