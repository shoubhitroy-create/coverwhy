# Non-publishing release preflight

This source-only maintainer tool does not authorize or publish anything. The
preflight itself does not invoke the trusted publisher. The separate
[local upload verification proposal](release-upload-verification.md) binds
actual files if independently reviewed and activated; the current published
version, public Action pins and PyPI references remain unchanged. Run the
preflight only from a reviewed trusted checkout.

## Exact candidate before release

Choose the candidate commit, its Git tree (`git rev-parse HEAD^{tree}`), and the
intended unused version. The preflight refuses abbreviated SHAs, a modified
checkout (including raw tracked blob bytes changed by line-ending filters), a
mismatched CLI/project/package-manifest version, an already present
candidate tag, a different workflow-dispatch revision, or inconsistent primary
production pins. Supply the *existing*, independently verified production
release commit and version; the preflight checks the existing local tag and the
README, quickstart and browser page's primary public install/Action examples.
It does **not** independently establish PyPI availability or tag authenticity.
Verify those from the official release/index before any version or pin change.

The primary README, quickstart and browser page must not mix a current public
production pin with a conflicting explicit Action or installation command.
The check recognizes direct `uses:`, `pip`/`pipx` version and release-archive
examples, and `uvx coverwhy@VERSION` in those three documents; it is not a
general Markdown, shell, or HTML parser and does not scan the entire docs
tree. An intentional non-production code example must be explicitly bounded
by `<!-- coverwhy-experimental-preview:begin -->` and
`<!-- coverwhy-experimental-preview:end -->` on their own lines, with the
visible, exact label `Experimental preview only (not a production pin).` on
the first nonblank line inside the block (plain text, Markdown bold, or an
exact HTML paragraph with optional `strong` formatting; not a hidden
comment or a sentence merely containing those words). The normal production examples must
remain outside preview blocks, and the executable browser version constant
must still name the current production release.

Local verification requires Git and Python 3.9+; the artifact step uses already
installed reviewed maintainer tools (`setuptools>=77`, wheel, build, twine).
For example, set the values to the exact reviewed local candidate:

```sh
python release_preflight.py candidate --commit "$CANDIDATE_COMMIT" --tree "$CANDIDATE_TREE" \
  --version "$CANDIDATE_VERSION" --production-commit "$PRODUCTION_COMMIT" \
  --production-version "$PRODUCTION_VERSION"
python release_preflight.py artifacts --commit "$CANDIDATE_COMMIT" --tree "$CANDIDATE_TREE" \
  --version "$CANDIDATE_VERSION" --production-commit "$PRODUCTION_COMMIT" \
  --production-version "$PRODUCTION_VERSION"
```

The artifact step builds local wheel and sdist, checks strict Twine metadata,
checks source/asset inventory, license, exact RECORD and all reviewed console
scripts using the existing independent wheel verifier, rebuilds a wheel from
the sdist with `pip --no-index --no-deps --no-build-isolation`, and separately
installs both wheels in fresh environments outside the checkout. It exercises
legacy 0/1/2 exit behavior, strict and advisory JUnit, local baseline help,
local history with two recorded runs and an explicit baseline reference,
launcher/demo/workbench, source-only editor boundary and all twelve additional
installed specialist routes. Build products are temporary and discarded; the
printed hashes refer to local preflight artifacts, not the final official
release package. No API calls, external uploads, tags, merges or release are
performed by the local checker.

## Manual hosted evidence

The separate `Release preflight (verification only)` workflow is available for
review in `.github/workflows/release-preflight.yml`. It is manual only, with
read-only permissions and no package publishing, artifact upload, tag creation,
OIDC token or approval job. After the workflow itself is reviewed and available
for manual dispatch, select the exact candidate ref and supply all five values.
It verifies actual OS, interpreter and architecture (including non-translated
macOS runtimes), runs full source tests and the offline artifact check on these
planned cells:

- Linux CPython 3.9, 3.10, 3.11, 3.12, 3.13, 3.14.
- Windows x86-64 CPython 3.9, 3.12, 3.13.
- Intel macOS CPython 3.12 and 3.13.
- Apple-silicon macOS CPython 3.12.

Verification dependencies are installed by hosted CI; the application remains
runtime-dependency-free. This is a native-runtime matrix, not certification of
all possible OS versions, Python/OS combinations or hardware. Each cell
rechecks the exact commit/tree/version/pins after packaging. Existing tests keep
platform-specific skips and documented expected failures visible. Neither an
unallocated/cancelled host nor a runner label alone is evidence of passing
native tests. The workflow does not replace the existing real-producer, actual
browser/VS Code, accessibility and human release review requirements.

The last job uses only the read-only [run-attempt](https://docs.github.com/en/rest/actions/workflow-runs#get-a-workflow-run-attempt)
and [attempt-specific jobs](https://docs.github.com/en/rest/actions/workflow-jobs#list-jobs-for-a-workflow-run-attempt)
endpoints. It checks the exact repository, workflow, dispatch event, Git
commit/tree, run ID and attempt; an explicitly named cell must have reported
completion/success and all required verification steps completed successfully.
Missing, queued, skipped, cancelled, failed, duplicate, wrong-identity or
incomplete receipts cannot count as passing cells. API job objects may omit an
individual `run_attempt`; the workflow fetches the specific-attempt endpoint and
cross-checks that field where available. A locally supplied saved receipt is not
cryptographically authenticated by this tool; retain the original read-only
provider evidence. A complete preflight report is not a production approval.

Saved receipt review can also be performed locally with the same exact five
candidate/current production arguments, plus:

```sh
python release_preflight.py review --commit "$CANDIDATE_COMMIT" --tree "$CANDIDATE_TREE" \
  --version "$CANDIDATE_VERSION" --production-commit "$PRODUCTION_COMMIT" \
  --production-version "$PRODUCTION_VERSION" --run run-attempt.json \
  --jobs attempt-jobs.json --run-id "$RUN_ID" --attempt "$RUN_ATTEMPT"
```

Exit 0 means the selected preflight checks returned successfully; exit 1 is an
incomplete review of required native cells; exit 2 is input, identity, build or
verification error. `release_authorized` is always false. A recorded `success`
can only attest the recorded verification work; it does not establish independent
users, review a code diff, approve a release or prove safety to merge. No local
command invokes the trusted publishing workflow.

## After verification, only with owner release approval

Keep the current public pins until the candidate's actual official release and
artifact provenance are verified. Choose an unused release version, align
metadata and release notes, and run exact versioned candidate verification.
Have a human maintainer review the release and explicit limitations, then
separately approve staging and any production action. If the tag, merge tree or
built release artifact changes, reverify the exact new object; local preflight
hashes must not be advertised as official PyPI hashes. Follow the existing
[release verification and rollback sequence](product-support-and-release.md).
No automatic publish trigger is added or enabled by this preflight.
