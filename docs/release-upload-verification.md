# Verify the actual upload artifacts (maintainer review proposal)

The candidate preflight builds disposable test distributions. Their hashes
cannot attest the later files produced by the publish workflow. This separate
source-only verifier checks the **already-built wheel and sdist** intended for
upload, plus their exact checkout identity. It never tags, dispatches, uploads,
publishes, requests credentials, or authorizes a release. It does not prove
that the caller's supplied commit/tree were reviewed by a human.

After independent native/producer/browser checks and owner review, supply the
exact reviewed commit/tree/version and Git ref. A production target requires
the fully qualified existing version tag `refs/tags/vVERSION` (peeled to the
reviewed commit); TestPyPI may use the exact version tag or an explicit existing
branch pointing to that reviewed commit. This does not create either ref.
When GitHub event variables are set they must agree. The checkout's project/CLI
version, independently maintained package manifest and every tracked blob must
agree; the checkout must be clean. Pre-release production availability and
public pin changes remain separate decisions under
[the release preflight](release-preflight.md).

```sh
# Use a trusted clean checkout and already-installed reviewed build tools.
# The explicit values are supplied from the independent release review,
# not inferred from an arbitrary artifact.
python release_upload_verify.py verify \
  --dist "$ACTUAL_DIST" --commit "$REVIEWED_COMMIT" --tree "$REVIEWED_TREE" \
  --version "$REVIEWED_VERSION" --ref "$REVIEWED_REF" --target testpypi \
  > "$VERIFICATION_RECEIPT"
```

For an owner-reviewed production tag select `--target pypi`, with matching
commit/tree/version/ref. The checker refuses the branch-as-production case.
Ensure the resulting receipt is saved outside the source and distribution
directories. No release/index query is made.

Checks on the exact supplied files:

- Require exactly the two canonical pure wheel/sdist names, regular bounded
  files, no extra distribution members, duplicate names, symlinks, special
  entries, or unplanned build inputs.
- Validate wheel metadata identity/dependency-free compatibility, package
  README, public license expression and project URLs against the literal
  reviewed PEP 621 project metadata, complete top-level/runtime/asset
  inventory, license file, console entry points, all RECORD hashes and sizes via
  `tests/verify_platform_wheel.py`. A substituted module with a recomputed
  RECORD still fails the source-byte comparison.
- Check the sdist's bounded expanded archive and exact source inventory
  against the reviewed tree before any source rebuild: the declared package
  assets and runtime, current explicit build/readme/test sources, and
  setuptools-generated metadata only. Generated setup configuration and
  source list are checked; package identity/metadata must match the direct
  wheel. This is deliberately the project's current setuptools layout, not
  a generic wheel/sdist validator. An intentional inventory/backend change
  requires corresponding review of the verifier.
- Run strict Twine on verified private byte copies, rebuild a wheel from
  the verified sdist (`pip --no-index --no-deps --no-build-isolation`), and
  independently verify the rebuilt wheel. Require its generated METADATA,
  entry points and top-level inventory to be byte-identical to the direct
  wheel using the same reviewed build toolchain; merely matching altered
  wheel and sdist metadata with updated RECORD hashes is not sufficient.
  Install each verified wheel in a separate new offline venv outside the
  source checkout. Exercise legacy gates, strict
  and advisory JUnit, baseline/launcher, local demo/workbench and installed
  specialist routes. The sdist rebuild is **not** a replacement upload
  artifact. No artifact is overwritten or repackaged by the verifier.
- Recheck the original files' names, SHA-256 and sizes, and checkout identity
  after verification. The receipt records the two exact original-file hashes,
  not a disposable build's hashes, and always says `release_authorized: false`.

A second check binds the downloaded distribution directory to the exact
verified build receipt before any proposed upload:

```sh
python release_upload_verify.py download \
  --dist "$DOWNLOADED_DIST" --receipt "$VERIFICATION_RECEIPT" \
  --commit "$REVIEWED_COMMIT" --tree "$REVIEWED_TREE" \
  --version "$REVIEWED_VERSION" --ref "$REVIEWED_REF" --target testpypi
```

Both commands return 0 only if the selected verification completes, or 2
when evidence is invalid, unavailable or inconsistent. A saved receipt is
not an authenticated signature; the second check is meaningful only with
an independently retained trusted receipt. The verifier assumes a reviewed,
trusted local checkout, build toolchain and workspace. It is not a hostile
build sandbox, network enforcement tool, or a guarantee against another
process replacing files after the last verification.

## Reviewed workflow integration proposal (local, not activated)

The local proposed `.github/workflows/publish-pypi.yml` now includes the two
checks; it is **not** an assertion that the currently published workflow or
repository has been changed. Its two existing triggers and production/tag
predicates, pinned checkout/setup/upload/download/publish actions, TestPyPI
and PyPI protected environments, and token permissions are preserved.
Human acceptance and environment protection are separate from these checks.
Do not run either publication path just to exercise this proposal.

### Manual and release-event identity

A future approved manual dispatch must supply the existing target choice and
three additional required values: **reviewed_commit**, **reviewed_tree**, and
**reviewed_version**. These must come from the explicit independent review of
the candidate source and release, not be filled by guessing from a downloaded
artifact. The build job compares the expected commit with the event SHA and
the exact checkout tree, ref, CLI/project/package version and raw tracked
bytes; a stale or absent value fails before any upload. Production manual
dispatch still requires the existing exact version tag. A staging branch can
be selected for the existing TestPyPI target.

A `release.published` event has no independently supplied review attestation.
The build job instead binds the event's exact published tag, commit,
checked-out tree and declared version; this is **event identity**, not proof
that a human reviewed the release. The actual workflow ref/SHA must identify
this workflow file at the event ref/commit. The existing production predicate
still excludes drafts and prereleases. The code records
`human_review_verified: false` and `release_authorized: false`; neither a
manual input nor an event tag constitutes a cryptographic review signature.
Obtain the separately required native/producer/human review and owner approval
before publishing a release or dispatching either publication target.

### Build, upload and same-attempt handoff

The build job performs its exact initial identity check, installs the reviewed
maintainer build tools, and uses one installed build-tool environment for the
direct build and subsequent offline source-distribution rebuild. The existing
runtime dependency contract is unchanged. It invokes
`release_workflow_binding.py verify` on the **actual two distribution files**
immediately before the existing upload action, using the previously reviewed
`release_upload_verify.py`. The verifier works on checked byte copies, checks
the exact original files again after verification, and never substitutes the
rebuilt wheel for the upload artifacts. The build job's finite timeout is
increased to accommodate the actual full installed checks. Verification
installs/rebuilds local temporary copies, but is not a hostile-code sandbox.

The upload name is now unique to the run ID and attempt; overwrite remains
disabled, missing files fail, and archive/retention behavior is explicit.
After upload succeeds, the build wrapper binds its actual returned artifact
ID, exact run/attempt, repository, event, workflow identity, commit/tree/ref,
version/target and original-file fingerprints into one compact job-output
receipt. The receipt is not placed in `dist/` or sent as a third distribution.
The pinned [upload](https://github.com/actions/upload-artifact/blob/cf430e030ddbb5b0abf93d22962f4752f3646cd9/action.yml)
and [download](https://github.com/actions/download-artifact/blob/9000827ccba6bdab643e8b6fd33ac0654aef8333/action.yml)
actions already support the exact artifact ID. Because the pinned download
implementation parses IDs as JavaScript numbers, larger-than-safe IDs are
refused rather than rounded. Missing or malformed IDs/receipts fail before
download; an empty selector must never default to all artifacts.

Both existing OIDC jobs download that exact one artifact ID in the **same
workflow run**, without new token scope, external run lookup or checkout.
Immediately afterwards, the literal workflow-owned isolated Python stdlib
guard checks the current attempt and expected event/target/ref/source
identity against the trusted build output and verifies the exact two
downloaded filenames, sizes and SHA-256 hashes. No downloaded package or
candidate project code is executed there. Links, special entries, extra,
missing, substituted, or changing files fail closed. Both targets reuse the
same inline guard step. The existing trusted-publish action follows
immediately, with its original environment and permissions; the hash check
does not bypass its protection. GitHub's action-level digest mismatch is
also explicitly configured to fail.

A failed job-only rerun can retain build outputs from an earlier attempt.
That earlier attempt cannot satisfy the current-attempt guard: rerun the
**whole workflow from its reviewed ref** after resolving the failure (and
reconfirm identity and authorization). Do not override the attempt check,
overwrite an older artifact, copy its output, or dispatch just the publish
job to work around missing evidence. See GitHub's
[workflow variables](https://docs.github.com/en/actions/reference/workflows-and-actions/variables)
and [rerun semantics](https://docs.github.com/en/actions/how-tos/manage-workflow-runs/re-run-workflows-and-jobs).

### Nonpublishing rehearsal and rollback

`python -m unittest test_release_upload_verify test_release_workflow_binding`
exercises the selected source/tool contract, including actual execution of
the literal inline hash-only guard against controlled local files. The
Ubuntu-only guard tests concern the existing Ubuntu publication jobs, not a
new cross-platform product claim. A local rehearsal can simulate a staging
branch's runner context against an actual reviewed local wheel/sdist, then
check exact disposable copies using the output receipt, with no real upload
or OIDC token. A locally simulated release event is not production approval.
Native acceptance, GitHub-hosted workflow behavior and actual protected
environment configuration must be independently verified before activation.

If the candidate fails, leave current production pins, published artifacts
and tags unchanged; investigate and review a fresh exact candidate instead
of disabling the guard. Any change to the merged tree, version or artifact
requires new exact verification. If a guarded release workflow proposal is
withdrawn before deployment, revert its isolated changes through normal
review and leave publication paused; do not use the old weaker flow to
publish an unverified candidate. After a genuine released defect, follow the
existing transparent yanking/uniquely versioned correction procedure rather
than moving tags or replacing a published file. Validate the official
TestPyPI/production artifacts and provenance after a separately authorized
publication before changing public pins. No credentials or environment
approval rules are changed by this proposal.
