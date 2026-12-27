# Start with one real developer problem

CoverWhy helps explain **what changed in saved evidence**. You do not need to
learn every diagnostic route or adopt another build, test or dashboard service.
Try a known sample, then choose one problem you already have.

This is the experimental **local platform preview** tested against isolated
candidate `48cff53`, not a claim about the public release. Use a trusted source
checkout or an explicitly reviewed local preview wheel. Existing released
coverage and JUnit commands retain their documented behavior. Don't request
an experimental version from PyPI until it has actually been published.

## 1. Run the demo

From the trusted source checkout:

```text
python -m coverwhy_platform demo
```

If the reviewed local preview wheel is already installed in an isolated
environment, run from a neutral directory instead (not an unfamiliar source
repository that could shadow installed Python modules):

```text
coverwhy-platform demo
```

**Read the first diagnosis.** Coverage rises from 40% to 80%, but covered
statements stay at eight. Ten statements stopped being measured. Check what
was included rather than celebrating better testing.

The rest of the demo shows saved-report discovery and CI/PR evidence. It runs
no project tests, executable artifacts, service or deployment. The demo copies
only its fixed reviewed sample bytes into a private temporary directory, which
must be writable. If that step fails, report the error or try the explicit
coverage example below; don't disable input safety.

## 2. Choose one task for today

The following commands use fixtures **in the trusted source checkout**. For
the installed launcher substitute `coverwhy-platform` for
`python -m coverwhy_platform` and use your own selected local file paths.
Don't assume a relative `examples/` directory or every source fixture exists
in the installed wheel. Use `coverwhy-platform catalog` and the selected
family's `--help` to check what your installation actually supports.

For a shorter orientation in the reviewed integrated local preview, use
`coverwhy-platform guide list` and
`coverwhy-platform guide show FAMILY WORKFLOW`. For the four curated tasks
with reviewed packaged samples, `--sample-paths` explicitly reveals verified
local sample paths and argument arrays when available. It doesn't execute a
producer, run a comparison, or package other source examples. If an example
is unavailable under protected reads, choose a trusted source checkout or
a reviewed copy-mode wheel installation; don't weaken safety checks.

### My coverage percentage changed unexpectedly

```text
python -m coverwhy_platform coverage examples/base.out examples/head.out --explain
```

**Look for:** eight covered statements on both sides; the file list and
measured total changed. Check the test selection, package filters and tool
versions. For your own project choose prior/current compatible saved Go,
coverage.py JSON, LCOV or Cobertura reports. No test rerun is needed to inspect
existing evidence; the report itself doesn't prove why a file was omitted.

### CI failed and I don't know where to look

```text
python -m coverwhy_platform ci examples/ci-doctor/before-test.txt
```

**Look for:** a compilation diagnostic and a reported nonzero exit with log
line positions. The actual job conclusion is unknown without corresponding
run metadata. Inspect the first diagnostic, then check the actual conclusion.
Use an existing trusted non-secret log, not an unsolicited link or whole repo.

### A Python API changed and I want to review the call shape

```text
python -m coverwhy_platform source-review parameter-contract examples/source-review/api-before.py examples/source-review/api-after.py --same-scope
```

**Look for:** two changed declarations and one newly observed. One now has
two required positional parameters instead of one; another gained a required
keyword-only parameter. Review call sites. Save two comparable versions of
the same logical `.py` source as ordinary UTF-8 files; no import or execution
is necessary. This is declaration evidence, not runtime compatibility proof.
These source samples are intentionally not installed as executable examples.

## 3. Other first tasks, only if relevant to you

| Problem | Local source example | Plain-language result |
|---|---|---|
| Static screenshot changed | `python -m coverwhy_platform test-quality screenshot-diff examples/test-quality-later/pixels-base.png examples/test-quality-later/pixels-changed.png --same-scope` | Two of 48 decoded pixel samples differ, maximum channel delta six. Use supported static 8-bit RGB/RGBA PNGs from the same viewport/scale. No screenshot acquisition or visual approval. |
| Generated API client naming changed | `python -m coverwhy_platform native-interop openapi-ids examples/native-interop/openapi-before.json examples/native-interop/openapi-after.json --same-scope --json` | One duplicate literal operation ID and one ID change. Review SDK naming. Use an already-generated non-secret OpenAPI JSON; no API request or credentials. |
| Release download integrity | `python -m coverwhy_platform native-supply checksums examples/supply-evidence-next/SHA256SUMS --file demo-artifact.bin=examples/supply-evidence-next/demo-damaged.bin --json` | One intentionally damaged selected file disagrees; the other manifest row wasn't selected and remains unknown. For real use obtain an independently trusted expected manifest, not a hash generated from the same candidate bytes. |
| C/C++ dependency evidence | `python -m coverwhy_platform native-supply depfiles examples/supply-evidence-next/dep-after.d --before examples/supply-evidence-next/dep-before.d --changed include/second.h --same-scope --json` | A direct recorded target depends on the selected header. Use its exact lexical depfile label and comparable compiler/preprocessor/target scope. An absent edge doesn't prove a rebuild is unnecessary. |

## 4. Bring your own saved evidence safely

- **Choose ordinary, trusted local files.** Use deliberately selected non-secret
  reports already produced by your own trusted tools. Don't run unknown code,
  build commands, web requests or packages to create evidence. Later protected
  routes refuse links, private names, network/ambiguous paths and unsafe
  selections. Don't rename secrets or copy arbitrary linked files to circumvent
  refusal; make a deliberately safe export at the trusted producer instead.
- **Establish the pairing.** Only use `--same-scope` when you know the saved
  inputs represent comparable logical artifacts and capture conditions. Omit it
  when uncertain. Not every route accepts this flag. Preserve native capture
  bytes and encoding (including NUL-delimited Git receipts); use a trusted
  byte-preserving export if shell text redirection might re-encode data.
- **Interpret, don't overclaim.** A difference is an observation; unknown
  means evidence is insufficient. Valid advisory reports can exit 0 with
  findings. Later preview invalid/unsupported/unavailable inputs exit 2. No
  findings is not a pass or permission to merge. Existing strict coverage/JUnit
  gates retain their documented meaning. Use `--json` for private detail, and
  review even anonymous slots/counts before sharing.
- **Take one next step.** Inspect the relevant file, log marker, declaration or
  native producer setting. Don't invent a receipt or run an automatic repair
  simply because the report lacks a definitive answer.

## Where to go next

- [Platform demo, discovery, doctor and CI](product-platform-preview.md)
- [First-wave family help and examples](first-wave-local-preview.md)
- [Exact later integrated native family routes](second-wave-local-preview.md)
- [Further reviewed local preview routes and beginner guide](third-wave-local-preview.md)
- [Four everyday report and source workflows](fourth-wave-local-preview.md): inspect a report ZIP, preserve selected old reports before a rerun on supported POSIX, review compatible report pairs, or review explicitly changed Python files.
- [Two saved CI artifact workflows](fifth-wave-local-preview.md): compare separately paired reports across two explicit ZIPs, or review a saved native artifact receipt against independently expected identity and optional exact bytes.
- [Curated first-use guide](first-use-route-guide.md), [testing first trials](novice-qa-preview.md), [runtime first trials](runtime-first-trial.md) and [native API/data capture cookbook](../examples/native-interop-cookbook/README.md)
- [Native supply capture contracts](../examples/supply-evidence-next/README.md):
  compiler depfiles, independently trusted checksum/LFS references, native
  saved pip/Node receipts, staged Git mapping evidence, and narrow explicitly
  selected OCI metadata. Don't conflate a working `.gitmodules` with a staged
  index or generate the expected LFS pointer from the same inspected bytes.
- [Native interoperability capture scope](../examples/native-interop/README.md)
  and [test-quality native examples](../examples/test-quality-later/README.md)
- [Saved repository review evidence](repo-review-later-preview.md)

Some specialized receipts require an explicit producer-side capture; there is
no universal automatic exporter. Do not assume later source-only routes or
fixtures absent from your actual catalog are available in this wheel. A useful
report of your experience is the real problem, producer/format, whether the
result changed your investigation, and an optional small synthetic
reproduction. Don't share private artifacts to establish adoption.

## Optional: install only a reviewed local preview wheel

No installation is needed for the trusted source demo. If you have an exact
reviewed local wheel file and Python available, create an isolated environment
in a directory you control. Replace the placeholder with the actual local wheel
path; this is not a download link.

**Windows PowerShell**

```powershell
python -m venv .venv-coverwhy-preview
.\.venv-coverwhy-preview\Scripts\python.exe -m pip install --no-index --no-deps "YOUR_REVIEWED_LOCAL_WHEEL.whl"
.\.venv-coverwhy-preview\Scripts\coverwhy-platform.exe demo
```

**Linux/macOS shell**

```sh
python -m venv .venv-coverwhy-preview
.venv-coverwhy-preview/bin/python -m pip install --no-index --no-deps "YOUR_REVIEWED_LOCAL_WHEEL.whl"
.venv-coverwhy-preview/bin/coverwhy-platform demo
```

This local preview has verified Linux Python 3.9, 3.12 and 3.13 evidence.
Native Windows/macOS acceptance remains separate; the syntax examples are not
native-host certification. If the exact reviewed wheel or Python is unavailable,
don't download an unreviewed build just to try this.
