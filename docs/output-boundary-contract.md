# Shared advisory stdout boundary (internal)

This is a conservative internal maintenance change to the local platform
preview, not another diagnostic capability. The platform entrypoint and the
selected advisory reporters use three standard-library helpers in
`coverwhy_safe_output.py`.

1. `stdout_is_pipe()` samples the current output stream **before** writing.
   Uninspectable streams are not assumed to be pipes.
2. `broken_stdout_error(error, pipe)` recognizes `BrokenPipeError` or EPIPE,
   plus Windows EINVAL/109/232/233 only for a pipe. ENOSPC/EIO and ordinary
   file/device write failures are not reclassified as closed pipes.
3. `discard_failed_stdout()` applies only after an unsuccessful final output
   write/flush. It redirects the descriptor where possible, drains the old
   stream best-effort, replaces the interpreter's stdout reference with a live
   null stream and closes the failed wrapper best-effort. It preserves the
   original migrated helpers' null-sink-open failure propagation. It is not
   a general context manager or a way to keep printing after failure.

The caller still owns its status, error wording, input validation, private
fields and serialization. The platform no longer imports a specialist profile
analyzer to implement this primitive. Migrated reporters retain their previous
local private alias names for focused error-path tests.

The reviewed pre-change tree had 22 identical pipe predicates, 19 identical
named broken-pipe predicates and 20 equivalent null-stream quarantine
functions. Only those exact behavior equivalents were extracted (excluding
comments, docstrings and the equivalent contextlib.suppress import spelling
from structural comparison). Other helpers with distinct null-sink-open
handling or inline policy remain unchanged, as do legacy coverage, JUnit and
baseline output/gate semantics.

Bounded report reads are **not** consolidated here: 24 inspected `_read`
implementations had different decoding, limits, link/private-file policy or
error semantics. Later migration needs explicit policy contracts and
adversarial parity tests rather than one permissive universal reader.

Tests: `python -m unittest test_safe_output_contract`, plus existing
report-specific output, diagnostic, legacy compatibility and launcher tests.
The contract tests exercise actual pipes, regular files, simulated Windows
error classes, persistent buffered failure, null-open failure and actual
interpreter exit after closing the reader. Native Windows/macOS results must
come from the candidate's own verification, not Linux simulation.
