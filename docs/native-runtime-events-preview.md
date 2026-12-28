# Saved native event and process boundary diagnostics (source preview)

Three additional proposed developer decisions, separate from earlier runtime
counter, file-descriptor settings, terminal status and generic command-output
comparisons. They use explicit selected already-saved evidence only. The
analyzer does not start a watcher, configure a terminal, read procfs, inspect
an active process, execute commands, parse shell syntax or use the network.

Run from the source checkout; these are not installed entrypoints or claims
of production adoption:

```sh
python -m coverwhy_native_runtime_events native-inotify-event-stream examples/native-runtime-events/inotify-le.bin --byte-order little --complete-stream
python -m coverwhy_native_runtime_events native-terminal-job-control examples/native-runtime-events/tasks.txt
python -m coverwhy_native_runtime_events native-argv-boundary-contract examples/native-runtime-events/cmdline.bin --expected-json examples/native-runtime-events/expected.json --complete-cmdline
```

All shipped examples are controlled synthetic records.

| Route | Different developer question | Supported saved producer shape |
| --- | --- | --- |
| native-inotify-event-stream | Does a watcher capture contain explicit overflow, invalidation or incomplete/ambiguous rename observations, instead of merely showing that a watch or epoll interest is registered? | Linux inotify native binary event structs (int32 wd, uint32 mask/cookie/len, optional NUL-terminated padded name). Explicit producer byte order required; bounded alignment, size, masks, cookies and required overflow shape. Exact single FROM then TO pairs only within one observed overflow segment, duplicate/reversed cookies ambiguous. Unknown bits make pair aggregates unavailable. Selected-stream completeness is caller attested; unmatched cookie groups do not prove dropped events. |
| native-terminal-job-control | Is a task recorded in its controlling terminal's foreground process group, in a different background group, or without a controlling terminal? | Selected newline-separated Linux proc stat rows, robust final parenthesis delimiting comm, state/ppid/pgrp/session/tty_nr/tpgid fields and optional numeric tail. No cross-record process-tree assertion. Duplicate displayed PID rejected. Unknown/inconsistent row fields remain inconclusive. No claim the task will receive a specific signal, stop, read successfully or that terminal modes are known. |
| native-argv-boundary-contract | Did selected native argument boundaries differ from the **explicit expected vector**, including empty arguments, extra/missing count, literal quote wrapping and a possible one-space joining observation? | Native selected proc cmdline NUL-delimited binary data contrasted with explicit JSON array of UTF-8 strings including argv[0]. Require final NUL and caller completeness before vector comparison. One-space join is a literal relationship in the middle differing spans (after matching prefix/suffix), not proof of shell word splitting. Literal quote-wrap relation is counted only for equal-length vectors. Live cmdline can be modified and does not independently attest original execve values. |

## Input and uncertainty

- Uses the existing anchored reader for explicit local regular files; no
  symlink, hardlink, traversal, discovery, report-named file opens or external
  producers. 4 MiB per input. Event count and numeric bounds checked before
  interpretation; incomplete binary records, invalid name padding, invalid
  overflow shape, modifier-only IN_ISDIR masks and inconsistent cookie
  flag encoding reject. For supported
  event records, observed overflow remains explicit and never implies a precise
  lost-event count. A repeated cookie across overflow segments is not paired.
- Native stat UTF-8 text accepted within prior line/record bounds. This parser
  uses the supported numeric prefix required by terminal job control and
  validates numeric tail syntax only; no CPU or memory fields inferred.
- Expected arguments are exact UTF-8 byte strings; actual arguments
  remain literal bytes, not coerced to Unicode. At most 10,000 tokens of
  up to 65,536 bytes each, bounded file total. Empty token boundaries retained.
  Missing final NUL or empty cmdline is inconclusive, not an exact zero-argument
  result. Output argument-count difference is net length difference, not
  an assertion which argument identity is missing. Mismatched positions are
  aligned by index, not inferred token identity.
- Default output reports fixed categories, aggregate counts and up to 200
  anonymous slots; no raw name, watch descriptor, cookie, PID, process
  name, tty/group ID, argv value or input filename. Larger-than-JavaScript
  safe integers use exact decimal strings through inherited lossless projection.
- Exit 0 means advisory output, not system health or a gate. Malformed or
  unsupported evidence may reject with 2 or supported partial shapes remain
  inconclusive. All completeness flags are caller attestations.

## Evidence status

Direct source CLI tests include ordinary, adverse, unsupported, malformed,
private-canary and closed-output controls. Native local controlled producer
tests are separate from the unit suite:

- Actual binary inotify events from a disposable owned directory, including
  create and a literal FROM/TO cookie pair. Queue overflow is synthetic only;
  no event flooding or external watcher used.
- Actual no-controlling-terminal proc stat snapshot from a new self-owned
  subprocess. A separate controlled PTY process exited nonzero and exact
  cause was not preserved; no PTY retry or bypass. Actual foreground and
  background cases therefore remain synthetic fixture-tested only.
- Actual self-owned subprocess NUL argv with non-ASCII and empty arguments,
  exact match against deliberately constructed vector and a separate literal
  split/one-space-reconstruction counterexample. No shell was invoked.

Native Windows/macOS producers, hosted CI and real user deployments are
unverified. These three route entries are proposed task-level additions,
not proof of three independent broad product families or genuine adoption.
