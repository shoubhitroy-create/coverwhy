# Offline Check Run next-action and retry preflight

This source-checkout helper plans **one** local create/update/no-op action
against saved documents. It never connects to GitHub, reads credentials,
creates a check, publishes annotations, registers a required check or
controls concurrent publishers. Keep its output private: the deliberate
request body can contain the already reviewed annotation paths.

Use the [offline assembly](check-annotation-plan.md) for the intended native
test and strict policy result, with independent expected assembly and patch
digests. Do not replace the intended body with an old success after a
native or policy failure.

An independently authorized publisher must save the following private
inputs before invoking the helper:

1. A direct current open same-repository `pull_request` event for the
   intended PR. Independently bind the canonical repository full name and
   numeric repository ID, PR number, exact tested current head (not a
   synthetic merge/ref string), fixed CoverWhy check name and expected
   authorized GitHub App ID. This initial offline contract refuses
   cross-repository/fork head contexts.
2. The exact [List check runs for a Git reference](https://docs.github.com/en/rest/checks/runs#list-check-runs-for-a-git-reference)
   response for that repository and immutable head, using the exact check
   name, `filter=all`, and **no** status or App filter that could hide
   competing same-name runs. Record the actual page size and follow all
   pagination. The endpoint may limit its view when a ref has over 1,000
   check suites; the caller must establish a complete relevant inventory,
   not declare completeness if truncated or uncertain. This strict
   preflight admits only zero or one run, therefore one saved page.
   Missing/ambiguous pages or more than one result are refusals, even if a
   preferred ID were supplied. The saved response body does not prove the
   original query or its pagination.
3. For one existing run, the independently retained real check-run ID of
   the intended current-run action. A named run is never automatically
   adopted without that ID. Obtain all
   [List check run annotations](https://docs.github.com/en/rest/checks/runs#list-check-run-annotations)
   pages for that exact run, record the page size and confirm pagination is
   complete. Even an existing run with zero annotations needs its saved
   empty first page. Count metadata in the Check Run object is not an
   independent listing. The same head and App name alone do not prove an
   existing run belongs to the intended current build.
4. The exact, original private assembly bytes, their captured SHA-256, and
   the independently expected exact candidate patch SHA-256.

These are caller assertions and locally compared document fields, not
authenticated evidence of the current server. Check-run records are
commit-scoped; an empty PR association array is not proof of association.
This conservative preflight rejects a record with contradictory or multiple
claimed PR associations, an unexpected App/name/head/ID, a missing
previously known ID, or a queued/running/incomplete check.

## Example: one saved existing run and two annotation pages

Supply the real independent metadata from the protected CI job. The
commands below read only files; they are not a publisher.

```sh
plan_rc=0
python -m coverwhy_check_run_retry \
  --event "$work/event.json" \
  --repository "$EXPECTED_OWNER_REPO" \
  --expected-repository-id "$REPOSITORY_ID" \
  --expected-pr-number "$PR_NUMBER" \
  --head "$HEAD_SHA" \
  --expected-check-name "CoverWhy / native tests and coverage policy" \
  --expected-app-id "$APP_ID" \
  --expect-id "$KNOWN_CHECK_RUN_ID" \
  --assembly "$work/assembly.json" \
  --expected-assembly-sha256 "$ASSEMBLY_SHA256" \
  --expected-patch-sha256 "$PATCH_SHA256" \
  --run-page "$work/run-page-1.json" --run-per-page 100 \
  --runs-filter-all --runs-complete \
  --annotation-page "$work/annotation-page-1.json" \
  --annotation-page "$work/annotation-page-2.json" \
  --annotation-per-page 30 --annotations-complete \
  > "$work/private-next-action.json" || plan_rc=$?
# Preserve the actual trusted native/policy/preview statuses independently.
```

For a complete zero-run inventory, omit the expected existing ID and all
annotation-pagination options. Never declare an empty inventory solely
because a previous create request timed out or had an ambiguous response.
Always re-read the live authoritative state first, through a separately
authorized process. A known ID missing from the listing is not a new
create opportunity.

## Deterministic plan

| Action | Local condition and request body |
| --- | --- |
| create | Complete saved zero-run inventory and no independently known ID. Original validated create body with its first bounded annotation batch. No check-run ID invented. |
| update | One exact independently bound completed run, previous fixed body validated, and its complete saved annotation list matches a whole-batch prefix of the intended assembly. Reassert the new intended completed conclusion/title/summary; append at most the single next missing batch, or omit annotations if only the core check outcome changes. |
| noop | One exact independently bound completed run with matching full fixed core and complete exact annotation inventory. No request body. |
| refusal | Ambiguous, incomplete, stale/mismatched, unsafe or malformed inputs; no plan/request emitted. |

The annotation prefix comparison is a multiset comparison of all sent
fields, not a count-only match or an arbitrary subset. Lists must have
exact declared page cardinality and none of the missing, extra, duplicate
or changed records. A partial first/second batch, unexpected prior
annotation, or an attempt to replace a larger previous annotation list
with a smaller one refuses rather than skipping, deleting, or repeating
annotations. The supported page size is 1–100, and each new annotation
request remains within the assembler's 50-row batch limit. Actual GitHub
updates append annotations; there is no deletion or automatic retry
protocol in this helper.

The JSON plan exposes only expected fixed context/outcome fields, intended
run ID (if any), expected digests, declared pagination status, saved and
hypothetical next counts, the planned batch index (zero-based) and the
intentional single request body when necessary. No arbitrary saved
event/response text, private server URLs, credentials or raw reports are
copied. The request body may disclose exactly the intended validated
annotation paths. The plan explicitly says authenticity, live current
state, network verification and posting are false.

A conforming plan preserves the requested policy/native outcome: exit 0
for an applicable passing check, otherwise the original declared native
exit, strict policy exit, or non-applicable failure status. A failed
rerun can therefore plan a failing update with a nonzero exit; a matched
failed run may be a no-op but is not success. A refusal exits 2 and emits
a fixed diagnostic only. The original actual native/gate status remains
authoritative; never use a later preflight refusal or exit to launder a
failing job into success.

Input JSON is bounded and explicitly selected, with linked paths, duplicate
keys and non-finite/malformed JSON rejected. The saved event and run listing
are each limited to 4 MiB; all annotation pages share the existing 4 MiB
list bound. The original assembly's existing size cap still applies.

## Live work still outside this preflight

An authorized live integration needs a trusted GitHub App installation
with appropriate repository Checks permission, a protected current-head
check, installation/repository binding, a durable mapping from intended
repo/head/check/App to real check ID, and a single-writer lock or equivalent
concurrency control. Read the live authoritative inventory and current PR
head immediately before any authorized write, refuse ambiguous or truncated
queries, ensure the previously captured native test and policy belonged to
that run, and validate the actual response. After any create/update
attempt, especially one with a lost response, capture fresh complete
inventory/listings and re-run this preflight before deciding on another
operation. Do not blindly retry an append or create; local plans are not
idempotency keys. Keep the original gate failure visible. A mandatory
check or branch-protection configuration requires separate maintainer
authorization and verification.

Saved files can be forged or stale; even a matching ID, head and exact
annotation inventory are not actual authentication, server freshness,
HTTP success, source provenance, or proof of hosted delivery. No URL
from an input file is followed, no API action is attempted and no
credentials are accessed.

Local controls use the real offline policy, coverage diff, annotation
projection, preview and assembly with controlled event/run/list fixtures:

```sh
python -m unittest test_coverwhy_check_run_retry
```
