# Find inputs for a local preview task

This is a curated **sixteen-task guide**, not another diagnostic inventory or
released feature list. In a reviewed local wheel that includes the proposed
guide route, use `coverwhy-platform guide list` and
`coverwhy-platform guide show FAMILY WORKFLOW`. In a trusted source checkout
the standalone interface remains:

```text
python -m coverwhy_first_use_guide list
python -m coverwhy_first_use_guide show repository-review range-series-review
python -m coverwhy_first_use_guide show test-ops acceptance-criteria
python -m coverwhy_first_use_guide show test-quality screenshot-diff --sample-paths
```

`show` explains the precise file count/shape, trusted producer, command
template, caller scope attestation, what the result means, and what anonymous
positions can identify. This is deliberately much shorter than the complete
family help/selector lists. It performs no producer or analyzer execution,
no repository discovery, no export, no filesystem writes, no network,
and no automatic review/gate. `--json` is a versioned fixed guide metadata
projection (not a diagnostic report). Exit 0 means guide delivered,
including a clearly unavailable sample; invalid guide commands exit 2.

The four prepared sample routes have fixed reviewed asset identities, sizes
and SHA-256 digests. `--sample-paths` explicitly opts in to display the
local installation paths and an exact argument **array**, not a shell
command. Each fixed asset is read with the normal bounded protected reader
and byte-verified; if any check fails, no partial paths are emitted. The
default output does not locate/read samples or display installation paths.
There is no path input or dynamic sample lookup. Do not include the resulting
local paths in a shared report. The other twelve tasks require your saved
inputs. Not every source example was packaged in the reviewed wheel.

Some local package managers hardlink trusted installed assets from a cache;
the analyzer's ordinary selected-file boundary deliberately rejects hardlinks.
If the locator reports unavailable, check the reviewed local wheel or
trusted source checkout. A fresh copy-mode installation of the verified
local wheel can avoid hardlinked sample assets; don't disable the reader or
copy arbitrary rejected user evidence as a workaround. This guide never
creates a copy, modifies the install, opens a browser, or automatically
executes the sample.

## Save a trusted producer output without recoding it

For the Git NUL-delimited receipts, prefer a byte-preserving capture of an
explicit command you have chosen in your trusted checkout. This optional
Python pattern is a producer-side example only, **not** an analyzer
operation. Choose a fresh receipt folder outside the checkout and a real
path you actually intend. It refuses to overwrite an existing file. A
failed producer can leave an incomplete capture: do not submit it as a
complete report.

```python
import subprocess
from pathlib import Path

repo = Path("PATH_TO_YOUR_TRUSTED_CHECKOUT")
receipt = Path("NEW_RECEIPT_FILE_OUTSIDE_CHECKOUT")
with receipt.open("xb") as output:
    subprocess.run(
        ["git", "status", "--porcelain=v2", "-z", "--branch",
         "--untracked-files=all"],
        cwd=repo, stdout=output, check=True,
    )
```

The other native capture examples in the guide are commands to choose and
run yourself on trusted selected inputs, not commands executed by CoverWhy.
No producer output authenticates scope by itself. Do not export credentials,
raw private records, or files you are not entitled to share.

## Findings from the real installed first-use walkthrough

The guide is based on an exact local candidate wheel for source commit
`48cff53e1086c882d5fa8f66927f2000e9642f11`. The earlier ten chosen tasks were
replayed end-to-end via a copy-mode offline install, in a neutral CWD without
user-site packages, with actual native Git/GCC/readelf/sha256sum captures
where stated, a reviewed static PNG sample pair, and an explicit curated
acceptance-criteria receipt. The installed launcher also produced identical
JSON from an explicit `python -S` run. This is not native Windows/macOS,
real application screenshot, or independent user evidence.

The old family-only help remains supported. The guide does not change
diagnostic output schemas, exit statuses, scope semantics or privacy
boundary. It explains existing anonymous references, including that
source-review Git comparison slots may have no original record ordinal.
A future human-renderer polish should add safe producer input positions
where they can actually be recorded, rather than revealing names or making
up slot identities. JSON report output is unchanged.


## Four practical report/source workflows

The later local preview guide also explains how to **inspect** an existing
report-only ZIP without extraction, **plan** an explicit private snapshot on
supported POSIX systems, **plan** compatible saved-report pairs, and **plan**
one selected changed-source review. See [the four everyday workflows](fourth-wave-local-preview.md).
The guide never creates, copies, extracts, compares or executes anything.
A snapshot copy is a separate explicit create command with a verified
reviewed digest in a trusted private POSIX directory; no overwrite or
native Windows creation. Run-pack/source review require reviewed local digest
and caller scope confirmation for actual comparison/review. These four
guide tasks introduce no bundled sample locations; use trusted explicit
local saved reports, roots or source files. Keep any opt-in local digest
and paths private.


## Compare two saved ZIPs and review a saved artifact receipt

Use `coverwhy-platform guide show report-archive plan` to review exact
compatible member pairs between selected archives and discover the private
confirmed-plan comparison. The tool never extracts, infers report scope,
or sums results across members.

Use `coverwhy-platform guide show actions-artifact review` for the saved
native Actions identity/receipt and independent exact-download digest workflow.
`review` is a **guide topic**, not an analyzer argument: the analyzer takes
the artifact/list and independent expectation JSON as its first two arguments.
It does not retrieve evidence or authenticate a saved receipt. Neither of
these two tasks supplies a bundled sample. [Fifth-wave local review](fifth-wave-local-preview.md)
explains exact inputs, confirmations and limitations.
