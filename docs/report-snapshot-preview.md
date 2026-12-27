# Preserve selected reports before the next run (source-only POSIX preview)

A test command may overwrite coverage or JUnit reports. Save the exact previous
files **before** running it again so a later comparison uses real prior bytes.

This is a source-only preview, not a command in an already published CoverWhy
release. Run these commands from a trusted checkout of this candidate. It
currently requires POSIX descriptor-relative directory operations.
Native Windows creation is deliberately unsupported; there is no unsafe
string-path fallback. Linux has been tested; native macOS has not.

## 1. Plan, review, create, verify

Choose the source directory and a new destination outside it, in a trusted
existing directory you own that is not group- or other-writable. Explicitly
list each report you want. For example, the following workflow assumes
`project` already contains the selected files and `saved-runs` already exists:

```sh
python -m coverwhy_run_snapshot plan ./project ./saved-runs/before \
  --report coverage/lcov.info --report test-results/junit.xml
```

The plan only reads the selected files, validates usable report formats and
shows anonymous report slots, formats and sizes. **No files are created.**
Review the selected paths from your command. Copy the confirmation digest
printed by that plan; repeat the same command with `create` and the digest:

```sh
python -m coverwhy_run_snapshot create ./project ./saved-runs/before \
  --report coverage/lcov.info --report test-results/junit.xml \
  --confirm PLAN_CONFIRMATION_DIGEST
python -m coverwhy_run_snapshot verify ./saved-runs/before
```

The digest binds the explicit selection, root and destination, file
identities and hashes, and destination-parent identity. It is an
acknowledgement of a specific local plan, **not** a signature or an approval
of the producer. If any selected input changes, prepare a fresh plan.

The resulting directory contains:
- `reports/` with exact report bytes under their original relative paths;
- `manifest.json`, the private complete *selected-file* inventory and SHA-256;
- `complete.json`, written last, binding that exact manifest's SHA-256.

The tool verifies all expected files and exact tree membership before and
after writing the completion marker. The marker alone is **never** sufficient:
run `verify` before using a snapshot. Verification checks the local selected
tree, exact report bytes, manifest, and format recognition. It does not sign
or authenticate these reports; a party able to rewrite the snapshot and all
hashes can create another internally consistent copy. JSON `--json` output
has the same anonymous report slots and status; no report text, source paths,
or per-report hashes are printed.

## 2. Compare with a subsequent completed test run

After verifying the baseline snapshot, run your own test command as usual
(outside CoverWhy). When it produces a second set of reports, create and
verify another new snapshot with the same chosen relative report paths and
equivalent runner settings. To compare reports use the original commands:

```sh
python -m coverwhy ./saved-runs/before/reports/coverage/lcov.info \
  ./saved-runs/after/reports/coverage/lcov.info --explain
python -m coverwhy_tests_cli compare ./saved-runs/before/reports/test-results/junit.xml \
  ./saved-runs/after/reports/test-results/junit.xml
```

Ordinary workspace and run-pack tools may be pointed at each snapshot's
`reports/` subdirectory **after explicit snapshot verification**. They do
not automatically authenticate the snapshot completion marker. Paths are
preserved, not renamed to ordinal report numbers: always confirm matching
relative paths refer to equivalent reports. No automatic pairing by slot.
Do not mutate a verified snapshot while comparing it.

The preservation tests exercised the existing Go, coverage.py JSON, LCOV,
Cobertura and JUnit report examples together, then overwrote the original Go
and coverage.py reports in a disposable fixture and verified the snapshot
still retained the earlier exact bytes. The ordinary coverage command
correctly explained the changed Go report using the preserved baseline.

## Safety and scope

* Select exact, existing, supported relative report paths. No recursive
  discovery, archive extraction, project configuration import, shell,
  test runner, registry or network request. Limits: 32 reports, 8 MiB each,
  64 MiB total, 512 KiB private manifest, at most 2,048 directory entries.
  Links, hardlinks, special files, parent traversal, unsafe/private names,
  duplicate paths and case/Unicode spelling aliases are refused.
* The destination must not exist, must be outside the opened source root,
  and must have a trusted existing parent owned by the caller and not
  group/other writable. The implementation anchors directory operations
  to descriptors, checks identities, creates new directories with mode 0700
  and creates files exclusively with mode 0600. It does not overwrite,
  rename, delete, or automatically clean up an existing path. All report
  contents are buffered and revalidated before any output; it rechecks the
  originals and the preserved bytes before reporting completion.
* If creation fails, a newly created partial directory may remain. Never
  treat a missing, partial or mismatched completion marker as complete.
  Even if a marker exists, independently verify exact contents. Do not use
  a failed destination for an automatic retry: inspect it locally and use
  a different new destination. No cleanup command is provided. File
  contents are flushed, but this is not a database transaction, a
  crash-durability guarantee, immutable storage, or protection against a
  privileged/same-user process changing the namespace **at any point** in
  the operation, including after validation. POSIX exclusive `mkdir` does
  not return an opened directory descriptor: if such a process swaps an
  empty owner-private directory into its place before the first `stat`,
  the subsequent checks cannot prove the inode is the one just created.
  Exclusive file creation still refuses existing file names, and nonempty
  replacement directories are rejected. Use a trusted local filesystem
  and stable, non-adversarial namespace throughout planning, creation and
  verification; POSIX mount provenance and ACLs are not established by
  this tool.
* **The saved reports and manifest are private, not sanitized.** Original
  report bytes may include names, paths, command output, credentials or
  other sensitive text. The manifest contains the original selected
  relative paths and content fingerprints. Keep the entire directory
  local/private and do not share it automatically. Verification refuses
  pack entries that are not owned by the caller or grant group/other
  permissions.
* A complete **selected snapshot** does not establish a complete test run,
  all shards, correct report producer, matching scope, or execution of
  tests. Confirm those facts separately. This tool never runs tests or
  decides whether a commit is safe to merge.
