# Explain frontend bundle and artifact footprint drift

When a frontend build has grown, the useful questions are which output files
or categories grew, whether a file changed name, and which inputs contribute
more reported bytes. This tool answers those questions from saved data. It
does not execute build tools, discover files, extract archives, download
reports, run gzip or estimate compression.

## Quick start

From a source checkout, compare the included demo esbuild metafiles:

```sh
python coverwhy_footprint.py --format esbuild examples/footprint/esbuild-before.json examples/footprint/esbuild-after.json
```

For a plain artifact manifest, use:

```sh
python coverwhy_footprint.py --format manifest examples/footprint/manifest-before.json examples/footprint/manifest-after.json --raw-budget 1800 --gzip-budget 1600
```

For the bundle plus matching, explicitly measured gzip manifests:

```sh
python coverwhy_footprint.py --format esbuild examples/footprint/esbuild-before.json examples/footprint/esbuild-after.json --measured-before examples/footprint/manifest-before.json --measured-after examples/footprint/manifest-after.json --raw-budget 1800 --gzip-budget 1600
```

Single input reports its listed footprint; two inputs compare previous then
current. One input may be `-` for stdin. `--json` emits a structured report.
By default names, paths, entry-point names and scope/compression descriptors
are withheld. Position numbers reference the supplied metafile maps (in
original input order) or manifest array. `--show-paths` intentionally includes
private paths for **local** review. Review any output before sharing it.

Returned exit 0 means the analysis completed, even if the listed footprint
exceeds the budget. Invalid input exits 2. There is no default budget gate.

## Five practical capabilities

1. **esbuild metafile import and accounting:** reads each reported output's
   exact byte count and reported input bytesInOutput. A shared module emitted
   in multiple outputs contributes to each output (not a unique source
   length). Per-output attribution cannot exceed output bytes; the difference
   is unassigned output bytes. These may include code-generation syntax,
   banners, maps or other data; they are not necessarily just overhead.
   Attributed input bytes + unassigned bytes = distinct listed output bytes.
2. **Saved manifest diff:** compares explicit file paths and exact integer
   sizes. It reports only-before and only-after counts and net byte changes,
   matched exact-path resize counts, growth/shrinkage bytes and total change.
   Same-size files need not have identical contents. Different declared scopes
   disable like-for-like comparison; a partial list describes only observed
   entries and cannot prove a file was removed.
3. **Output and module drivers:** ranks positive and negative changes in
   actual reported bytes, separates script/stylesheet/source-map/image/font
   and other extension categories, and shows emitted bytes by module input
   category (lexical node_modules path versus other input paths). The tool
   groups shared explicit entry-point/category evidence into possible rename
   candidates, but **never** assumes two hashed chunk names identify the same
   file. The unmatched entries remain unmatched in accounting. Changed build
   settings, scope, tree shaking or input text could affect attribution;
   changes are not causal diagnoses.
4. **Measured gzip evidence:** optional per-file gzip lengths from an
   explicitly supplied measurement manifest can be analyzed separately from
   raw bytes. Gzip comparisons require every listed file measured and the
   same declared per-file compression profile in both reports; partial totals
   are explicitly unavailable. Raw and gzip sizes are never mixed. The sum of
   individual gzip members is not the size of a compressed tar/zip or network
   transport. The tool does not estimate gzip from raw byte counts.
5. **Budget advice and drivers:** explicit integer byte limits can be applied
   to the current raw listed sum and/or fully measured gzip listed sum. An
   exceeded budget is identified, including its byte margin. A list that
   declares incomplete scope cannot establish that the actual scope is
   within budget. The report ranks the largest growth and shrinkage entries,
   along with raw category changes and the attributed-vs-unassigned
   accounting reconciliation. Text shows the strongest few drivers; JSON
   includes up to 20 rows per ranking with total counts.

## Explicit artifact manifest format

Create or export this JSON in your own packaging/measurement workflow. The
analyzer itself only reads it; no file listed in a manifest is ever opened.

```json
{
  "schema": "coverwhy-footprint-manifest-v1",
  "scope": "frontend-release-dist",
  "complete": true,
  "gzip": {
    "algorithm": "gzip",
    "measured": true,
    "mode": "per-file",
    "profile": "same-compressor-version-and-parameters"
  },
  "files": [
    {"path": "dist/main.js", "bytes": 10000, "gzip_bytes": 4000},
    {"path": "dist/theme.css", "bytes": 2000, "gzip_bytes": 800}
  ]
}
```

The gzip descriptor and gzip_bytes fields are optional; omit both when you
have only raw file sizes. A gzip byte count represents a complete measured
gzip member (at least 20 bytes), not a ratio or assumed value. Set complete
true only if every file in the declared logical scope is represented. Scope
descriptors and compression profiles must be exactly equal to be compared;
choose descriptions consistently and update the compression profile if its
settings change. Declaration is not independent verification.

For esbuild companions, the measurement manifest must declare complete true,
contain exactly the same output paths and list the exact same raw sizes as
the saved metafile. The caller must ensure measurements refer to the same
output **contents**: equal names and byte counts alone cannot prove content
identity. The analyzer does not inspect output files.

Manifest paths are exact logical relative POSIX-style identities. Traversal,
empty components and ambiguous slash/drive aliases are rejected. No physical
path is opened or resolved; case differences and Unicode normalization are
not guessed. esbuild output keys remain exact producer paths, except
lexically aliased output keys within an export are rejected to prevent
obvious double-counting. esbuild input/module keys are opaque producer
identities, including virtual names.

## Evidence and limits

The example files are actual native esbuild 0.25.12 metafiles generated in a
local demo with two JavaScript entries, a shared chunk, a lazy chunk,
stylesheet and source maps. Only the demo's lazy string and CSS were changed.
The gzip manifests were independently constructed by reading the demo
output bytes and measuring each with Python gzip level 9 and mtime zero;
each file length matched its corresponding esbuild output bytes. The analyzer
itself performed no builds or compression.

The outputs changed from 1,603 to 1,863 B (+260); input attribution increased
115 B and unassigned bytes increased 145 B, reconciling exactly. Script
outputs increased 72 B, maps 145 B, CSS 43 B. Measured per-file gzip grew
from 1,461 to 1,627 B (+166). The renamed hashed lazy chunk was left
unmatched, with an entry-point candidate hint. This is a demo, not usage by
an independent developer or a real-world performance claim.

Inputs are capped at 16 MiB, 20,000 output files, 50,000 modules, 200,000
attribution edges, two million JSON structural elements and 64 nesting
levels. Paths/keys and descriptors are bounded. Byte counts and aggregate
totals must be nonnegative integers no larger than 2^53-1 so JSON consumers
can represent them exactly. Duplicate keys/paths, invalid numbers, references
to undeclared inputs, attribution larger than the output and incompatible
measurement companions fail closed. No deployment, package size, network
transfer, user download cost or code-change causation is inferred.
