# Compare two Go integration runs without uploading their coverage

If your CI builds an instrumented executable with `go build -cover`, you may
already have two **directories** of `covmeta.*` and `covcounters.*` files, not
two text reports. You can keep your existing Codecov checks and compare these
locally without CI credentials, a service account, or a second test run.

**Why not just convert the directories?** In a native Go 1.22.12 test, keeping
only the metadata for a three-statement binary made `go tool covdata textfmt`
return success and write three zero-hit statements. At that point the text
looks like an ordinary 0% result. The helper below checks that the counters
exist **before** invoking the converter. It refuses to diagnose a missing
artifact as a coverage drop.

## Five-minute trial on your own two saved runs

1. Choose the **same job, OS, package-selection flags, and scenario set** from
   two trusted, completed runs. Extract the directories separately and leave
   them unchanged. Each directory should contain data for just one binary
   build; that binary may have run multiple times. Build IDs need not be
   identical across the two runs. If the artifacts are already text files
   beginning with `mode:`, use `coverwhy before.out after.out --explain`
   instead; text alone cannot tell you whether the binary counters were lost.
2. Use Go 1.20+ and an activated Python 3.9+ environment with CoverWhy
   installed (for example, `python -m pip install "coverwhy==0.8.0"`).
   The [comparison helper](../../examples/go-integration-trial/compare_runs.py)
   is a standalone Python script in this repository, not a wheel entry point.
   Save it locally as `compare_runs.py`, or run it from the checkout:
   ```sh
   python examples/go-integration-trial/compare_runs.py "before run" "after run"
   ```
   The helper only reads the two local directories, runs the installed Go
   converter and CoverWhy, and discards its temporary text profiles. There is
   no uploader. The initial package installation may need internet access.
3. Read **covered statements** and **measured statements**, not just the
   percentage. In the native example, the same Go binary covered **3/3 → 2/3**
   when the second run exercised one fewer path. That is a difference in the
   reports, not proof the code got worse. Exit **0 is advisory**, not a green
   quality gate. If the helper says **No comparison** (exit 2), check the
   named side, recover the original counters, and try again. Do not mint a
   zero profile or fabricate missing input to make it pass.

This check catches missing or unmatched metadata/counter filenames, empty
files and converter warnings, not every missing run. If five processes were
supposed to run and four produced counters for the same build, the directory
can still look valid. Check your job/shard inventory separately. If multiple
binaries share a directory, use per-binary artifacts; this recipe intentionally
does not guess which files to combine. Ignore unrelated files, but do not
point this helper at a live directory while a test is writing to it.

As a real-code sanity check on Go 1.22.12's own `cmd/gofmt`, running both
`gofmt -l` and `gofmt -d` versus only `gofmt -l` produced 98/466 → 95/466
covered statements. Go's own `covdata percent` rounded those to 21.0% →
20.4%. These were controlled local runs, not evidence that the Go team uses
CoverWhy.

**For an opt-in trial:** Keep reports and filenames private. If you want to
give feedback, a sentence is enough: “I ran this on two artifacts from my own
Go job; the result was useful / already obvious / wrong / an error because …”.
Running the bundled acceptance test is a demo, not an independent project trial.

**Reproduce the check:** with Go and installed CoverWhy on PATH, run
`python tests/go_integration_trial_native.py` from the checkout. It compiles
and runs a tiny local Go program, checks a valid comparison, and verifies that
incomplete inputs yield no diagnosis. It needs no external module downloads.
