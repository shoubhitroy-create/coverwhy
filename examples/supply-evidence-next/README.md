# Native supply evidence preview (source-only, local)

These five standalone routes are additive source experiments. They do not
alter the production CLI, wheel, browser, Action, release or existing
diagnostic packages. They require the shared `coverwhy_evidence_io` boundary
from the local integration candidate; run them from that source checkout.
No producer is executed by the analyzer. Only explicitly chosen regular
local evidence files are read, no report path is followed, no registry
or database is contacted. All results are advisory. A zero finding count
does not authenticate a producer, establish complete scope, or certify
a build, release, dependency, loader state or repository.

## Ten exercised questions, seven conservative broad developer decisions

The first-wave supply package had 100 tested reason codes grouped into
fewer developer problems. This later wave exercises ten useful questions, grouped conservatively
into seven broad developer decisions (SN-02/03, SN-06/07 and SN-08/09
are grouped). Do not count all reasons, formats or switches:

| ID | Question | Concrete evidence |
|---|---|---|
| SN-01 | Do the actual bytes of explicitly selected whole release artifacts match an independently trusted saved checksum manifest? | Real GNU sha256sum two-artifact manifest, damaged file, selected vs unselected scopes. Not archive-member verification or comparing recorded digests. |
| SN-02 | Did my Git LFS checkout leave me a pointer instead of the materialized file I need? | Actual Git LFS v3.6.1 generated pointer reselected as the object, result unknown (not false success/failure). |
| SN-03 | Does a selected materialized LFS object match its pointer's recorded SHA-256 and exact size? | Actual pointer and original bytes match; equal-sized different bytes fail digest alone. LFS-specific object/protocol diagnostic, not an arbitrary second checksum format. |
| SN-04 | Which recorded compiler output targets directly depend on the exact changed inputs I selected? | Native GCC -MM -MP depfiles with an escaped header path, one changed dependency matches. No Make execution or inferred rebuild graph. |
| SN-05 | Is a recorded stage-zero Git submodule pin missing its mapping, or a mapping missing its pin? | Native Git NUL index/config with one unmapped and one orphan record; conflicting stages are separate uncertainty. |
| SN-06 | Did my pinned submodule object revision or recorded gitlink scope change between selected exact index receipts? | Native Git stage records for a changed full object ID and a new gitlink; no checkout/traversal. |
| SN-07 | Did the recorded source URL text of an exact same submodule path change? | Native Git config receipts on same logical path; never accesses or resolves URL. |
| SN-08 | Did the ELF dynamic metadata's direct NEEDED entries or order change? | Native GNU readelf shared-library fixtures: two candidate entries, reverse comparison reports both absent. Not runtime resolution or package linker declarations. |
| SN-09 | Did the recorded ELF shared-object name (SONAME) change? | Native shared-object builds with distinct SONAME values, no ABI compatibility guarantee. |
| SN-10 | Did the ELF recorded RPATH/RUNPATH search declarations change? | Native shared-object builds use RUNPATH then RPATH; no actual loader resolution. |

Also implemented: before/after compiler dependency-edge drift per exact
matched target, under explicit scope attestation. It is useful evidence,
but not counted as a separate new capability because the existing build
graph analyzer already covers dependency-graph changes.

## Actual saved local producer fixtures

Fixtures are **controlled synthetic project contents, generated using real
local tools**, not mined from external developers or proof of adoption:
GNU coreutils sha256sum 9.7, Git 2.56.1, Git LFS 3.6.1, GCC 14.2.0,
GNU readelf 2.44 (Linux x86-64). The native shared-library fixture binaries
are not shipped or executed; only the tiny `readelf -dW` text outputs.
Git synthetic index object IDs are intentionally not claimed to reference
real existing remote commits. No external host is contacted by the test.

Run these commands (all exit 0 for valid advisory output, including findings;
malformed/unsupported/unavailable input exits 2):

```bash
python -m coverwhy_supply_evidence_next checksums examples/supply-evidence-next/SHA256SUMS --file demo-artifact.bin=examples/supply-evidence-next/demo-damaged.bin --json
python -m coverwhy_supply_evidence_next lfs examples/supply-evidence-next/example.lfs --object examples/supply-evidence-next/example.lfs --json
python -m coverwhy_supply_evidence_next depfiles examples/supply-evidence-next/dep-after.d --before examples/supply-evidence-next/dep-before.d --changed include/second.h --same-scope --json
python -m coverwhy_supply_evidence_next gitlinks examples/supply-evidence-next/git-after.stage examples/supply-evidence-next/git-after.config --before-index examples/supply-evidence-next/git-before.stage --before-config examples/supply-evidence-next/git-before.config --complete-scope --json
python -m coverwhy_supply_evidence_next elf-dynamic examples/supply-evidence-next/elf-before.txt examples/supply-evidence-next/elf-after.txt --same-scope --json
```

Examples of evidence producers, run only on a trusted selected checkout:

* [GNU sha256sum](https://www.gnu.org/software/coreutils/manual/html_node/sha2-utilities.html):
  `sha256sum demo-artifact.bin demo-second.bin > SHA256SUMS`. Use unescaped
  plain relative labels (possibly spaces) in GNU text/binary-flag format,
  not shell expansion, BSD syntax, escaped newline names or NUL output.
  The supplied manifest must itself come from a trusted publication. This
  is not signature/authentication or registry verification. Each selected
  artifact is supplied explicitly as a label plus local path. The analyzer
  never opens arbitrary paths from a manifest. Unselected manifest rows
  are unknown, not missing disk files.
* [Git LFS pointer v1](https://github.com/git-lfs/git-lfs/blob/main/docs/spec.md):
  `git lfs pointer --file demo-artifact.bin > example.lfs`. Supported strict
  three-line canonical text form (with Unix newline) and SHA-256; extensions,
  other versions (including the historical hawser.github.com alias) and
  unsupported sizes abstain. A selected object with an unsupported pointer
  prefix is inconclusive, not asserted corrupt materialized bytes. LFS storage is not opened.
  Actual selected materialization is bounded to 16 MiB; this intentionally
  does not verify large objects beyond that limit.
* [GCC dependency options](https://gcc.gnu.org/onlinedocs/gcc/Preprocessor-Options.html):
  native fixture `gcc -MM -MP -MQ build/example.o -Iinclude src/example.c`.
  Supports a narrow emitted Make rule subset: line continuation, escaped
  space/hash/backslash, dollar escapes, ordinary exact tokens and header
  phony declarations. It rejects unresolved Make expansion, wildcard,
  recipe, order-only, ambiguous duplicate rules, Windows drive colon
  forms, assignment/equals syntax, and unsupported quoting. No path resolution; lexical input names
  have to match exactly. `--same-scope` attests the same target naming and
  producer/config scope, not complete dependency collection. `-MM` may omit
  system headers. Preprocessor options and generated or indirect dependencies
  can alter scope. An absent edge is not proof a rebuild is unnecessary.
* [Git stage records](https://git-scm.com/docs/git-ls-files) and
  [Git config records](https://git-scm.com/docs/git-config):
  save `git ls-files --stage -z` and
  `git config --null --no-includes --file .gitmodules --list` separately.
  Check that each producer completed; this preview does not run them.
  Stage entries require ordinary tracked modes, one SHA-1/SHA-256 object
  width per receipt and valid NUL delimiters. Config keys support only
  exact submodule path/URL mappings; other configuration does not establish
  checkout state. Failed commands/partial captures must not be supplied as
  complete. `--complete-scope` is explicit caller attestation of equally
  complete, comparable exact repository/index/config scopes. Git worktree
  and submodule contents, relative URLs, branch/active/status/update policy,
  authentication, and remotes are not verified.
* GNU readelf: `LC_ALL=C readelf -dW selected.so`. The native fixtures
  use GNU linked shared objects with different `-Wl,-soname,...`,
  `-Wl,-rpath,...`, new/old dtags and one additional linked dependency.
  Requires a complete C-locale GNU dynamic table with matching declared
  row count and NULL terminator (or the exact no-dynamic-section message).
  Only known NEEDED, SONAME, RPATH and RUNPATH string records are compared;
  unknown tags are not interpreted. `--same-scope` attests comparable
  binary artifact/context identity. It does not resolve environment,
  `$ORIGIN`, dynamic dependencies, real loader search order, or ABI/runtime
  behavior. Missing/changed declarations are observations, not causes.

The shared protected file reader enforces local explicit nonlinked file
selection, ancestor/link checks, fixed diagnostics and bounds. Text
receipts are limited to 4 MiB/20,000 rows, detail capped at 2,000 findings,
Make dependency work/edges capped at 50,000. The checksum workflow caps
64 selections, per-artifact 16 MiB and combined artifact bytes 64 MiB.
Default output includes only fixed code vocabulary, bounded counts and
anonymous slots, no raw path/URL/library/hash/object data. Slot meanings:
checksum manifest row and selection ordinal; LFS selected object slot;
dependency target rule or changed-input ordinal; Git index/config native
record row ordinal; ELF dynamic entry ordinal (header excluded, direction
implied by code) or before/candidate slots. Inspect original evidence
locally to understand details. JSON or text is stdout only; no writes,
executions or uploads. See shared boundary limitations for native OS
validation and POSIX mount provenance.

## Second batch: actual pip/Node plus OCI selected evidence

The same source-only package adds four related routes and eight exercised diagnostic questions. Independent
review grouped these into **five broad developer decisions** (SN-11/12,
SN-13/14, SN-15, SN-16/17 and SN-18).
The new groups are about distinct developer tasks, not output codes:

| ID | Developer question | Concrete test evidence |
|---|---|---|
| SN-11 | Did the actual saved installed-package receipt agree with a selected pip installation plan/report, or are recorded names/versions or requested state different? | Native pip install reports for locally built tiny synthetic versions 1.0.0 and 1.0.1, native inspect receipts; equal context required. |
| SN-12 | Does recorded direct-install provenance agree with the intended source descriptor (archive hash, URL, VCS revision, subdirectory or editable directory mode)? | Actual pip local-wheel direct_url/archive observations, synthetic VCS/editable mismatch controls; no claim index-derived source is available in inspect. |
| SN-13 | Would a saved package export declaration no longer map an exact chosen import subpath, or map to a different literal target under the same explicit condition set? | Actual Node 24.24.0 resolution-only oracle over controlled local blank modules; candidate explicitly blocks previous subpath. |
| SN-14 | Does one package's declaration choose different literal targets under explicitly supplied active condition groups? | Native Node development vs default condition resolution differs; analyzer does not execute files or assert runtime behavioral incompatibility. |
| SN-15 | Do a selected OCI index's basic platform declarations cover required platform queries, and agree with digest-bound selected image config metadata? | Synthetic spec-shaped selected exact bytes: required platform absent/ambiguous, nested index withheld, platform architecture contradiction. Grouped as one platform-metadata decision, not native platform compatibility. |
| SN-16 | Are the caller-selected direct image manifest/config/layer descriptor references supported, actually available and exactly byte-bound in the supplied local OCI graph? | Verified synthetic index→manifest→config→tar closure; substituted manifest bytes rejected before parsing; unselected/untraversed descriptors explicit. Digest-check reasons not counted as another separate checksum feature. |
| SN-17 | Do a selected OCI image manifest's layer order and uncompressed digests agree with the config rootfs diff-ID sequence? | Reversed actual selected tar digest sequence produces two mismatches; count mismatch separately; compressed diff-IDs unknown without decompression. |
| SN-18 | Did an ordered selected set of OCI layer tar changesets mask previously recorded files via whiteouts or opaque directories, or leave required files not visible? | Controlled USTAR layers, same-layer re-add survives whiteout, opaque directory removes prior children, alias/duplicate/link/absolute/truncated input rejected. |

Two actual native pip and Node producer fixtures:

```bash
python -m coverwhy_supply_evidence_next pip-receipts examples/supply-evidence-next/pip-install-1.0.0.json examples/supply-evidence-next/pip-inspect-1.0.1.json --same-scope --fresh-target --json
python -m coverwhy_supply_evidence_next node-exports examples/supply-evidence-next/node-before.json examples/supply-evidence-next/node-after.json --subpath . --subpath ./feature --conditions import,node,node-addons,module-sync --conditions require,node,node-addons,module-sync --conditions development,import,node,node-addons,module-sync --same-scope --json
```

* [pip installation report v1](https://pip.pypa.io/en/stable/reference/installation-report/)
  and [pip inspect report v1](https://pip.pypa.io/en/stable/reference/inspect-report/):
  generate separately on a trusted chosen environment. The checked-in
  receipts came from native pip 26.3 installing tiny controlled synthetic
  wheels offline into disposable targets (`--no-index --no-deps
  --no-compile --target ... --report ...`), then `pip inspect --path ...`.
  They contain the synthetic temporary path strings and native producer
  environment metadata, never user/project private paths. No runtime
  imports, dependency resolution, registry lookup, package build or
  installation is done by this analyzer. Compare exact normalized
  distribution name and recorded version text, not PEP 440 semantic version
  equivalence. Same explicit scope and equal environment marker maps
  required. Fresh-target attestation is necessary for requested marker/
  unmatched installed package review: a dry-run/install report frequently
  includes only transactions and is not a complete environment inventory.
  Index-download URL need not be recorded in inspect's installed direct_url.
  URL comparison is exact recorded text, no normalization or authentication.
  Selected direct archive SHA-256, VCS commit and editable metadata are
  recorded observations, not actual installed file integrity or source
  access. Unsupported report v2, ambiguous names, invalid source descriptors
  or missing required fields reject (exit 2).
* [Node package exports](https://nodejs.org/api/packages.html): declare
  exactly selected subpaths and active condition sets; `default` applies
  automatically in declared property order, nested unmatched branches
  can fall through, matched null blocks. Native Node 24.24.0 oracle used
  `import.meta.resolve` and `require.resolve` on blank module fixtures
  with the saved two package declarations; no fixture package module was
  imported or executed. Analyzer supports only exact dot/subpath entries,
  conditional objects and safe package-relative literal targets. No array
  fallbacks, wildcard patterns, mixed condition/subpath objects, URL/
  encoded escapes or legacy exports-absent/null module resolution. Those
  cases abstain. No runtime resolution, file existence, ESM/CJS execution,
  import/require loader equivalence or package identity beyond exact declared
  names and caller scope is established. Query matrix bounded to 128.

Controlled **synthetic OCI spec fixtures, not native Docker/container runs**:

```bash
DIR=examples/supply-evidence-next
python -m coverwhy_supply_evidence_next oci-overlay --before-layer "$DIR/oci-base.tar" --layer "$DIR/oci-base.tar" --layer "$DIR/oci-top.tar" --require-file app/config --require-file app/replaced --require-file app/data/old.txt --same-scope --json
# Only the four explicitly named fixture blobs are selected:
BLOBS=()
for NAME in oci-manifest.json oci-config.json oci-base.tar oci-top.tar; do
  DIGEST=$(sha256sum "$DIR/$NAME" | cut -d' ' -f1)
  BLOBS+=(--blob "sha256:$DIGEST=$DIR/$NAME")
done
python -m coverwhy_supply_evidence_next oci-graph "$DIR/oci-index.json" --platform linux/amd64 "${BLOBS[@]}" --json
```

* [OCI image index](https://github.com/opencontainers/image-spec/blob/main/image-index.md),
  [manifest](https://github.com/opencontainers/image-spec/blob/main/manifest.md),
  [descriptor](https://github.com/opencontainers/image-spec/blob/main/descriptor.md)
  and [config](https://github.com/opencontainers/image-spec/blob/main/config.md):
  exact selected SHA-256 digest and size must match actual bytes before
  manifest/config metadata are interpreted. This is not a remote registry,
  signature or image provenance check. Direct OCI image manifests/config
  and regular uncompressed/gzip/zstd layer descriptor bytes supported.
  Nested indexes, artifacts, other media/digest types, embedded data,
  compressed diff-ID verification, ambiguous platform variant and missing
  explicit blobs are unsupported or uncertain. No descriptor URL/data
  pointer is followed. Basic exact OS/architecture/variant metadata only;
  no OS version/features or runtime compatibility claims. Limits: 2,000
  aggregate descriptors, 64 selected blobs, 16 MiB/blob, 64 MiB total
  selected bytes and bounded aggregate JSON work; repeated content hash
  cached once. No decompression or extraction.
* [OCI layer changesets](https://github.com/opencontainers/image-spec/blob/main/layer.md):
  regular-file/directory-only uncompressed USTAR subset generated locally
  with Python standard tarfile, not complete arbitrary image layers.
  Explicit lower→upper stack order applies a layer's whiteouts to observed
  lower paths before additions in the same layer. Same-layer new content
  remains visible; opaque whiteouts mask lower children. Duplicate names,
  absolute/traversal paths, nonregular files, sparse/PAX/GNU extensions,
  path-type replacement without explicit deletion, wrong whiteout parent/
  marker extent, appended streams or truncated archives reject. No tar
  extraction, actual content replacement/hash comparison, runtime volume
  mount, symlink resolution, environment or image execution. Stack not bound
  to a manifest; caller selects complete comparable stacks via --same-scope.
  Maximum 16 ordered layers/stack, 5,000 members/layer/visible paths,
  16 MiB/layer, 64 MiB selected bytes per stack plus work cap. Partial
  stacks do not establish absence beyond the explicitly checked records.

Through the independently reviewed second batch, the later wave has 9
registered family commands, 18 exercised problem questions and **12
conservative broad decisions** (initial seven plus audited five), not products, native compatibility
certifications, adoption, or an installed release. This includes grouped
SN-02/03, SN-06/07 and SN-08/09 from the first batch and excludes the
previously covered dependency graph drift decision.

## Third batch: frontend debugging and JVM package evidence

Two native-file diagnostic routes addressing six named questions;
independent native replay groups these conservatively into **four broad
new decisions** (SN-19/20, SN-21, SN-22, SN-23). SN-24 remains useful
JVM-specific service registration evidence but is withheld as a separate
count because prior package entrypoint/provider-availability work overlaps. The selected generated
source map lookup, source-map text integrity and before/after mapping drift
are separate debugging decisions. For Java, selected effective multi-release
entries, bytecode header target compatibility and ServiceLoader declaration
reconciliation are separate. Manifest launcher class observations are
additional but not counted, because prior package artifact inspection
already covers generic declared entrypoint presence.

| ID | Developer question | Actual evidence and limitation |
|---|---|---|
| SN-19 | Which preceding source-map segment maps an explicitly selected generated position, or is it unmapped/ambiguous? | Native Node 24.24.0 TypeScript transform payload and SourceMap.findEntry oracle. A duplicate generated coordinate has distinct original mappings; abstain rather than choose one. |
| SN-20 | Do selected generated/original text bounds and embedded source contents agree with recorded source-map coordinates? | Native transformed fixtures pass; synthetic astral-character UTF-16 bound and stale embedded contents fail. Grouped coordinate/text integrity, no proof of actual file provenance. |
| SN-21 | Did recorded source-map segment positions/original mappings change between explicitly comparable generated coordinate scopes? | Native transform of amended source, plus controlled same-position source identity/mapped-to-generated-only change. Changed mappings are evidence, not semantic source regression. |
| SN-22 | Which actual multi-release JAR entry corresponds to the selected Java feature, and does that effective entry change between archive snapshots? | Native OpenJDK 21 JarFile oracle for Java feature 8/11/21; candidate loses version11 overlay, Java11 selects changed base. Actual selected member bytes compared, not loaded. |
| SN-23 | Are effective JAR class-file major/minor header versions compatible with the explicit target Java feature, including recorded preview indicator? | Actual javac target headers 52/55/65; candidate base class65 exceeds declared8/11 targets. Synthetic preview/malformed header checks. Not runtime/class verifier or API compatibility. |
| SN-24 | Does a saved ServiceLoader descriptor name a provider class unobserved in the selected JAR's target-effective members? | Actual jartool archive service file declares present Provider and absent Missing. External provider classes or module declarations remain unknown. |

### Source-map preview (zero-based generated line/column)

```bash
DIR=examples/supply-evidence-next
python -m coverwhy_supply_evidence_next source-map "$DIR/source-after.map.json" --before "$DIR/source-before.map.json" --generated "$DIR/source-after.js" --source "1=$DIR/source-after.ts" --lookup 0:0 --lookup 0:4 --lookup 5:6 --same-scope --json
```

Actual synthetic local source maps were produced by native Node 24.24.0
module.stripTypeScriptTypes in transform/sourceMap mode (experimental
Node API), using a tiny controlled TypeScript enum declaration before/after
an added comment. Inline source-map JSON emitted by the producer was
decoded into explicitly selected fixture JSON; generated JavaScript fixture
omits only the inline footer and its trailing blank separator lines and was
not executed. Native module.SourceMap.findEntry recorded the oracle for
selected positions; equality is checked only where the mapping is unique.
Unlike a single-return native consumer, this analyzer surfaces conflicting
duplicate generated-position mappings rather than guessing one. A mapping
may be a predecessor from an earlier line and not a direct exact source
position; that is clearly reported. Source-slot values are 1-based indices
into the supplied candidate map's sources; original/generated coordinates
are zero-based recorded UTF-16 code units (not user stack trace 1-based
line/column). See [ECMA-426 Source Map](https://tc39.es/source-map/) and
[Node SourceMap API](https://nodejs.org/api/module.html).

Supported flat version 3 Base64 VLQ mappings, lengths 1/4/5, nondecreasing
generated columns, bounded source/name indices, exact source label/root
identity, optional embedded contents and explicitly selected strict UTF-8
text files. No indexed sections, unsorted generated columns, unsupported
range/scope extension semantics, unpaired surrogate source text, bare CR
or Unicode line separators, URL/sourceRoot resolution, fetching referenced
files, auto-reading sourceMappingURL, code execution, actual runtime stack
symbolication, or generated-source parity verification. Embedded text
alone is weaker than caller-selected source text; supplied bounds do not
establish true revision identity. Empty maps/one-field segments do not
measure code or test coverage. Limits: 4 MiB per map/generated/source
text, 100,000 mapping segments/lines, 10,000 source/name list entries,
128 explicit queries, 16 selected originals and 32 MiB combined original
text. Coordinate predecessor observations are not proof of code that ran.
--same-scope attests comparable saved generated-coordinate scopes for
before/after structural mapping analysis; different generated code can
explain legitimate position changes.

### JAR preview (declared feature versions, no class loading)

```bash
DIR=examples/supply-evidence-next
python -m coverwhy_supply_evidence_next jar "$DIR/jar-after.jar" --before "$DIR/jar-before.jar" --release 8 --release 11 --release 21 --entry banner.txt --entry example/Provider.class --same-scope --json
```

Fixtures are **controlled local Java source compiled with actual OpenJDK
21.0.13.1 javac and packed by native jartool modules**. The installed
runtime image lacks ct.sym for --release, so synthetic no-custom-API
sources used actual -source 8/11/21 -target 8/11/21; these produce
class-file major headers 52/55/65, not proof of old-JDK API/runtime
compatibility. Java 21 JarFile with explicit Runtime.Version.parse and
getJarEntry/getRealName verified selected base/11/21 resource and class
entries without loading or executing fixture classes. A separate native
resource check confirmed a versioned-only entry is absent for declared8
and selected for declared11. Candidate jar drops version11 entries and
places a target21 Provider class in base. Oracle exact observations are
checked, not native Java8 or Java11 execution.
See [JarFile JDK21](https://docs.oracle.com/en/java/javase/21/docs/api/java.base/java/util/jar/JarFile.html)
and [JVM class file format](https://docs.oracle.com/javase/specs/jvms/se21/html/jvms-4.html).

This narrow analyzer reuses existing protected package ZIP directory,
header and bounded CRC/inflation helpers; it never extracts archives.
Only explicit regular local archive bytes (max16 MiB compressed) are
read. Existing ZIP64/split/header overlap/special-member/ambiguous
casefold-name/expanded size limits apply. Manifest main attributes
support UTF-8 continued lines, LF/CRLF, canonical META-INF/MANIFEST.MF
and case-insensitive Multi-Release true. Versioned paths use
META-INF/versions/N/... for decimal feature 9–255. Versioned META-INF
entries are outside the supported runtime view; non-enabled version
overlays are noted, not selected. Effective archive/member query
scope is explicit and case-sensitive within the conservative ZIP
boundary. No general ClassLoader/classpath/module graph, JAR signing,
Manifest Class-Path traversal, verification of actual JVM implementation
config/boot APIs or class resolution, complete bytecode validation,
runtime loading, execution, or external service/provider search.
A provider/class missing from this selected JAR may be elsewhere.
Class major/minor header observations are not an
UnsupportedClassVersionError prediction for the actual runtime.
Preview class header records are separate: feature must match, and
--preview-enabled only attests the caller-declared flag; no actual runtime
flag test. Up to 8 declared Java targets, 128 entry×target queries,
bounded aggregate service-provider work. Source/member ordinals, counts
and version numbers only in default JSON; no raw names, paths, source
content, hashes or module payloads.

Through the third independently reviewed batch, the later wave contains
eleven registered family routes, twenty-four named questions and **sixteen
conservative broad decisions** (12 prior + four audited in this batch). These figures are editorial
groupings for actual local advisory workflows, not products, adopters,
production release functionality or proof of demand.

## Fourth batch: module exposure and actual link evidence

Three additional native workflows, five candidate broad developer
decisions (subject to independent review). Direct compile-time package
export metadata and deep-reflection open metadata are grouped as one
module exposure decision; changes to direct module requirement modifiers
form another. Service declarations are examined but not counted again.
Static-vs-normal pkg-config output, actual linker inclusion records, and
actual discarded input-section evidence answer three different linking
questions. No tool is run by the analyzer and no link or load success is
inferred.

| ID | Developer question | Actual evidence and caveat |
|---|---|---|
| SN-25 | Which explicit named consumer lost/gained package export or deep-reflection open declarations on the same module? | Native JDK21 jar --describe-module with unqualified to qualified export and changed qualified opens. Does not evaluate module graph/runtime flags. |
| SN-26 | Did direct JPMS requirement modifiers or target declarations change, including static/transitive? | Actual compiled module descriptors change both modifiers; recorded declarations only, not resolved readability. |
| SN-27 | Did static-only link flags/private requirement clauses change while ordinary pkg-config link output stayed the same? | Native isolated pkg-config1.8.1 synthetic .pc receipts; candidate keeps 2 normal tokens but static 5→2. No library lookup or linker execution. |
| SN-28 | Which actual saved GNU ld archive-member/as-needed-library inclusion/reference records changed? | GCC14.2+GNU binutils2.44 native controlled archive link; additional extra.o selected by new symbol reference. No inference that absent record means library no longer required. |
| SN-29 | Which actual saved GNU ld discarded input-section records changed rather than only the headline binary size? | Native controlled same-link-flags before/after: archive .text.unused discard disappears; other new zero-size discarded records, recorded byte sum differs. No causal GC or actual retention guarantee. |

```bash
DIR=examples/supply-evidence-next
python -m coverwhy_supply_evidence_next jpms "$DIR/jpms-before.txt" "$DIR/jpms-after.txt" --access fixture.api=java.logging --access fixture.reflect=java.xml --same-scope --json
python -m coverwhy_supply_evidence_next pkg-config "$DIR/pkg-config-before.json" "$DIR/pkg-config-after.json" --same-scope --json
python -m coverwhy_supply_evidence_next link-map "$DIR/link-before.map" "$DIR/link-after.map" --same-scope --json
```

* [JDK jar --describe-module](https://docs.oracle.com/en/java/javase/21/docs/specs/man/jar.html)
  and [JLS module declarations](https://docs.oracle.com/javase/specs/jls/se21/html/jls-7.html):
  native OpenJDK21 compiled tiny local module descriptors and produced
  the saved root named-module description text. No fixture classes or
  modules were loaded. Supported explicit named root descriptor header,
  standard exports/opens (qualified/unqualified), open-module flag,
  requires modifiers, uses/provides/contains/main-class records and
  bounded exact ASCII Java identifiers. Header URI is opaque and never
  dereferenced. Automatic modules, alternate release-specific descriptor
  selection, unknown producer records, duplicate/contradictory declarations
  and Unicode identifiers outside this subset abstain. Named non-java.base
  receipts must contain their java.base requirement record; missing base,
  self-requires and duplicate main-class records are rejected. Package queries
  select an external named consumer; direct export metadata is not
  actual runtime access, and open metadata concerns declared deep reflection,
  not all ordinary reflection. Open-module flag does not establish
  package existence without a corresponding recorded package. No module
  path/graph/unnamed modules, dynamic --add-exports/--add-opens, runtime
  access check, source or class execution. Same explicit module identity
  and caller-attested comparable scope required for drift observations.
* [pkgconf options](https://github.com/pkgconf/pkgconf/blob/main/man/pkgconf.1):
  capture stdout of successful same-context pkg-config --libs,
  --static --libs, --print-requires and --print-requires-private calls,
  one exact package at a time. The supplied JSON envelope
  pkg-config-link-receipt-v1 has exactly schema, package, normal_libs,
  static_libs, public_requires and private_requires fields; native fixture
  output is actual recorded text serialized in that envelope. Producer
  calls ran locally against two isolated synthetic .pc directories using
  explicit PKG_CONFIG_LIBDIR and empty PKG_CONFIG_PATH. They did not
  resolve actual library files. Supported exact POSIX-style tokenized
  saved flags, ordinary requirement operator/version text, repeated
  flag/requirement occurrences and literal sequence comparison, at most
  4,096 tokens or requirement rows per field. No executing flags,
  resolving .pc files/version constraints, interpreting flags as a link
  command or diagnosing all static link failures. Static-only occurrence
  means a token multiset difference, not a semantic library identity.
  Header-only empty outputs can be valid; successful producer completion
  and comparable package/search/sysroot/context are caller responsibilities.
* [GNU ld map output](https://sourceware.org/binutils/docs/ld/Options.html):
  native Linux GCC14.2.0 compilation of controlled C objects, GNU ar
  archive and binutils2.44 link with --gc-sections,-Map=..., stable
  relative object names, no generated executable run. Exact supported
  text section headers Archive member included to satisfy reference by
  file (symbol), As-needed library included to satisfy reference by file
  (symbol), Discarded input sections, standard adjacent known section
  boundaries and final complete-map OUTPUT marker. Supported record section
  headers must precede the script/memory-layout marker (and Memory
  Configuration heading when present); misplaced sections abstain. Wrapped records
  handled within narrow non-space object names and bounded hex fields.
  Unrecognized linker/dialect/section layouts, malformed/truncated
  maps and ambiguous records reject; absent sections remain uncertainty.
  Multiple exact records are counted, not guessed unique object files.
  Compare exact recorded item/reference/symbol and section/object/size
  tuples; compiler-generated temp paths and renamed archive labels may
  legitimately appear as new/absent records. No resolving archives/symbols,
  inferring retained sections from absent discard records, comparing
  actual binary byte sizes or claiming every discard was dead-code GC.
  Saved byte totals are reported input-section byte sums, not actual unique
  runtime memory. --same-scope attests comparable target/flags/linker
  invocation and logical naming. Native text fixtures remove only trailing
  presentation whitespace/blank footer separator lines to meet repository
  text hygiene; parsed native record content is unchanged.

The fourth checkpoint adds three family commands and five candidate broad
decisions to sixteen independently audited prior groups (14 later-wave
routes, 29 named questions, 21 candidate broad decisions pending this
batch's independent overlap review). This is not a release, independent
adoption, or a demand measurement.

## Readable output and real-project capture checklist

The default human text projection names observed facts in plain language:
for checksum verification, exact matches out of selected artifacts,
mismatches, unselected manifest entries and actual bytes read; for LFS,
selected byte-match, mismatch or materialization not established plus
recorded/actual byte sizes. Other routes show fixed native summary metrics,
selected scope attestation, review observations and anonymous record
references. Detail lists and lookup rows are capped; the exact bounded
JSON output remains unchanged. Human text and JSON never imply a merge,
release, safety or compatibility pass, and raw paths, identifiers, URLs,
commands, hashes and file content remain withheld. The reader uses fixed
ASCII-safe text to avoid changing behavior on non-Unicode consoles.

For ordinary projects, use the corresponding registered platform route
where installed in a local preview. Source-path examples above refer to
the repository checkout, not guaranteed packaged demo assets. The first
nine native-supply routes are exposed in the earlier integrated local
preview; the other five are isolated later candidate routes until an
explicitly reviewed integration includes them. None of these preview
routes implies a previously published stable release supports them.

**Release artifacts.** Obtain an expected checksum manifest from an
independently trusted publisher/verified publication record, not by
hashing the same candidate under test. Explicitly associate each
manifest label with a selected local file:

```bash
coverwhy-platform native-supply checksums SHA256SUMS --file "release.whl=./release.whl" --file "release.tar.gz=./release.tar.gz"
```

This path was checked against the actual previously saved official
CoverWhy 0.7.1 PyPI artifact digest record and the corresponding locally
downloaded wheel/sdist: 2/2 matched, 180,877 bytes read. A disposable
one-byte changed copy produced one digest mismatch and one unselected
record. This is an actual maintained project artifact check, not an
independent developer user's trial; the trusted-hash check did not fetch
or alter anything.

**Git LFS.** Compare the expected pointer from the intended committed or
staged snapshot with the actual selected working-tree file. For an LFS
tracked file in your chosen repository, capture the recorded blob:

```bash
git cat-file blob HEAD:path/to/file > pointer.lfs
coverwhy-platform native-supply lfs pointer.lfs --object path/to/file
```

Check that the reference command succeeded and the selected blob is
really an LFS pointer. For the staged version specifically, use
:0:path/to/file instead of HEAD:path/to/file. Do not generate an
expected pointer from the same bytes being verified (that proves
nothing about the repository reference), and do not fetch or open
.git/lfs storage through the analyzer. The selected materialized-byte
limit remains 16 MiB.

**Git submodule index consistency.** For comparisons against the staged
index, capture the staged configuration blob rather than an unrelated
working-tree copy:

```bash
git ls-files --stage -z > stage.txt
git config --null --no-includes --blob :0:.gitmodules --list > mappings.txt
coverwhy-platform native-supply gitlinks stage.txt mappings.txt --complete-scope
```

Only attest complete comparable scope when both commands succeeded and
the recorded index and mapping scopes match your intent. --blob explicitly
selects the staged configuration without following includes; no remote is
contacted. If intentionally comparing working-tree configuration, the
--file .gitmodules form captures that different evidence; do not silently
claim it is the staged mapping. A native local controlled repository
confirmed that the staged mapping matches the staged gitlink, whereas
an unstaged path edit alone creates the expected unmatched-index and
unmatched-mapping observations.

**OCI exact selected byte binding.** For a trusted selected index or
manifest, the --blob key must be the expected descriptor SHA-256 and
the value an explicitly chosen path to the corresponding local content.
For integrity checks, do not recalculate the key from the potentially
changed candidate bytes; that would leave the intended reference
unbound instead of testing it. The earlier controlled example calculates
keys only for known-good already-created fixture blobs. This analyzer
does not discover a layout, follow URLs, unpack an OCI archive or
automatically open descriptor paths. Real compressed, linked or
extended-format layer stacks often fall outside the narrow overlay
subset; report that limitation rather than claiming general container
filesystem or runtime verification.
