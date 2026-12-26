# Did a command fail, run out of resources, time out, or get cancelled?

A CI log may contain exit records, resource errors and retries together. The same
number can have very different meanings. For example, exit code 137 is not proof
of an out-of-memory kill. Review the producer's actual message and its context.

In a checkout containing the experimental modules:

```console
python -m log_run_failure candidate.log
python -m log_run_failure candidate.log --json
```

This source-preview command reads one local UTF-8 text job log or piped standard
input. It uses the same bounded input and privacy safeguards as CI-log diagnosis.
It doesn't run, kill, retry, or contact any service. A successful diagnostic
exit does not mean the original job succeeded; this is never a gate.

## Five kinds of actionable evidence

1. Identify process exit records (GitHub-style process messages, Azure Pipelines
   Bash/PowerShell task messages, GitLab exit records, GNU time summaries).
   Zero and nonzero exits are distinct. Their line references let you locate
   the original message. Repeated records can refer to the same process.
2. Explicit Unix signal terminations from GNU time or a shell process-status
   diagnostic. The numeric Unix signal name is only a common name where known;
   mapping can vary by platform. A numeric exit code by itself is never decoded
   as a signal. Recognized Windows exit values are shown as *possible* NTSTATUS
   values only where an explicit rendered runner operating-system group confirms
   Windows and is not contradicted by another detected OS.
3. Recognized runner timeout and cancellation messages are separate. Multiple
   outcome types are not a single verdict: a job may cancel other steps, time
   out, then print an exit code from cleanup. Cancellation does not establish
   who cancelled it.
4. Retry-group evidence recognizes rendered `nick-fields/retry` action attempt
   boundaries plus that action's explicit outcome messages, including its
   final-failure message following the closed final group. It does not infer the
   final result from the last arbitrary exit record. Missing/out-of-order or
   conflicting markers leave final outcome unknown. A retry may execute a
   different command; it is not evidence of flaky tests.
5. Explicit resource evidence (disk-full messages, memory allocation failures,
   reported OOM-kill markers) is reported separately from process exits. Use
   these lines when examining runner/storage/memory limits. A memory error is
   not necessarily an OOM kill; a kill is not necessarily a memory error.

Evidence uses physical line references from the supplied log. Counts represent
records, not distinct failures. Each output list retains at most 128 records
and counts omissions, and at most 32 retry sequences with up to 100 attempts
each. Long lines over 4,096 normalized characters are not analyzed. Reports
omit original paths, commands, names and arbitrary raw text but could still
reveal sensitive numeric values or operational patterns; review before sharing.

## Public producer references

- [Azure PowerShell task messages](https://github.com/microsoft/azure-pipelines-tasks/blob/master/Tasks/PowerShellV2/task.json)
- [nick-fields/retry implementation](https://github.com/nick-fields/retry/blob/master/src/index.ts)
- [Microsoft NTSTATUS reference](https://learn.microsoft.com/en-us/openspecs/windows_protocols/ms-erref/596a1078-e883-4972-9bbc-49e60bebca55)

Native Bash termination output has been reproduced on Linux. GitHub/Azure/Windows
and retry fixtures exercise documented or source-confirmed message shapes;
they are not native hosted-runner or Windows verification.
