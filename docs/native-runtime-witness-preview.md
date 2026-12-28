# Native saved runtime witnesses (isolated source preview)

These ten proposed task routes use the **shared explicit-file boundary**. They
do not run a command, attach to a process, read a running process or database,
look up a file named by evidence, or assume the user's OS is Linux. The command
takes one or two files already saved by the caller. This is an additive
source-only module, not an installed console command or an expansion of the
published CoverWhy release.

Run from the source checkout:

```sh
python -m coverwhy_native_runtime --help
python -m coverwhy_native_runtime signal-delivery-evidence examples/native-runtime/status.txt
python -m coverwhy_native_runtime effective-capability-contract examples/native-runtime/status.txt --required-bit 0 --required-bit 1
python -m coverwhy_native_runtime mount-visibility-topology examples/native-runtime/mountinfo.txt --literal-path /PRIVATE_CANARY_MOUNT --complete-capture
python -m coverwhy_native_runtime core-collection-restrictions examples/native-runtime/limits.txt --pattern-file examples/native-runtime/core-pattern.txt
python -m coverwhy_native_runtime virtual-address-aperture examples/native-runtime/maps.txt --window 0x1000 0x5000 --requested-bytes 0x1800 --complete-capture
python -m coverwhy_native_runtime sqlite-wal-checkpoint-progress examples/native-runtime/wal.json
python -m coverwhy_native_runtime open-lookup-attempts examples/native-runtime/open.trace --complete-capture
python -m coverwhy_native_runtime positive-short-io examples/native-runtime/io.trace --complete-capture
python -m coverwhy_native_runtime child-wait-terminal-evidence examples/native-runtime/wait.trace --complete-capture
python -m coverwhy_native_runtime rename-sync-order-evidence examples/native-runtime/sync.trace --complete-capture
```

All shipped example inputs are controlled synthetic, not independent
real-world uses. These route IDs represent separate **proposed developer
decisions**; they are not counted as actual demand, release features, or
ten proven distinct broad marketing categories. Closely related existing
diagnostics (general CPU/memory pressure, syscall error counts, file
permissions, crash reports, command termination and replica offsets) are not
counted again.

| Route | Distinct developer question | Explicit saved producer shape and important boundary |
| --- | --- | --- |
| signal-delivery-evidence | Does my task have a currently pending signal also blocked in this thread? | Linux proc task status SigPnd/ShdPnd/SigBlk/SigIgn/SigCgt masks. Signal numbers are bit positions plus one, not guessed architecture-specific signal names. Shared pending blocked here is **not** blocked in the whole process. No signal sent by analyzer. |
| effective-capability-contract | Is an explicitly required Linux capability bit missing in the process's recorded **effective** set? | CapEff/CapPrm/CapInh/CapBnd/CapAmb, optional NoNewPrivs/Seccomp. Require caller-supplied bit numbers, not guesses from an errno or file mode. No permission guarantee, policy bypass instruction or automatic requirement inference. |
| mount-visibility-topology | Are multiple mount records attached at one literal mountpoint, perhaps hiding previously visible objects? | Linux mountinfo ID/parent and escaped root/mountpoint. Reports literal stacked records, exact parent links, cycles, outside-view parents. Does not determine which mount is effective, traverse mounts or claim read/write access. |
| core-collection-restrictions | Is an ordinary file-core dump subject to a recorded zero soft core/file-size limit, or was a pipe handler recorded instead? | Linux limits and separately saved core pattern text, without displaying pattern. Pipe behavior is not controlled by the same RLIMIT_CORE file-size test. Empty/unobserved field remains unknown. Does not inspect handlers, dump memory or claim a core will be produced. |
| virtual-address-aperture | Does a saved mapping inventory leave a contiguous gap large enough in an explicitly selected address aperture, even when the sum of unmapped bytes would suffice? | Linux maps, ordered nonoverlapping ranges. Exact half-open arithmetic; total unmapped and largest gap withheld unless caller attests full capture. Addresses and paths withheld. A gap isn't proof of allocatability, alignment or physical capacity. |
| sqlite-wal-checkpoint-progress | Is an already recorded SQLite checkpoint missing progress frames, rather than actually refreshing everything? | One row with native busy/log/checkpointed column names from a saved SQLite checkpoint result. Supports object or one-element JSON row array. Frames, not bytes or WAL file length. busy=0 doesn't imply all frames checkpointed; -1/-1 means unavailable. Analyzer neither opens SQLite nor performs a checkpoint. |
| open-lookup-attempts | Which literal recorded open candidate spellings failed with which known errno, including subsequent successes? | Selected Linux strace open/openat lines in a single explicit capture, no timestamps/-ff/-yy. Relative paths are not resolved; raw path, PID and descriptor withheld. The same spelling is not file identity or proof of recovered lookup. |
| positive-short-io | Did positive read/write returns complete fewer bytes than requested? | Selected strace read/write lines; quoted/truncated buffer or pointer supported. Separate zero return, errors, full and positive short. Never equates short I/O with lost bytes or assumes retries, normal EOF or message completion. |
| child-wait-terminal-evidence | Did an observed parent process exit zero despite decoding a nonzero or signalled child wait? | Selected strace wait4 calls with supported WIFEXITED/WEXITSTATUS or WIFSIGNALED/WTERMSIG plus displayed parent terminal line later in the same capture. Unknown/duplicate/out-of-order terminal records are inconclusive. Never infers child requiredness, identity across PID reuse or bugs from parent success alone. |
| rename-sync-order-evidence | Is successful annotated source sync observed before a successful rename, with later successful parent-directory fsync annotation(s)? | Selected strace -yy fsync/fdatasync/rename/renameat; absolute simple literal path spellings only. Cross-directory rename asks for both parent annotations. A repeated rename cannot reuse an old source-sync association. No crash-durability proof, descriptor type/identity inference, write coverage or storage persistence conclusion. |

## Capture and privacy boundary

- Linux text inputs are UTF-8, bounded to 4 MiB, 100,000 rows, and 8,192
  characters per row. Native array/map identity is exact and numeric masks
  and addresses fit 64 unsigned bits. Arithmetic uses Python exact integers,
  not floating-point. JSON projection emits integers beyond the inclusive
  JavaScript safe range +/-9007199254740991 as exact decimal strings,
  including aggregate values; smaller integers and booleans retain type.
- Shared `read_selected_bytes` rejects disallowed local paths, links, hardlinks,
  non-regular/oversized/changing evidence. No input path in reports or errors.
- `--complete-capture` is a caller attestation only. Omitted, contradictory or
  unsupported records produce `inconclusive`, never a gate pass. Recorded
  positive facts may remain reviewable when absence cannot be established.
- The deliberately narrow strace grammar supports selected single-line
  records, optional plain displayed numeric PID prefixes, simple unescaped path
  strings, known successful numeric/errno results and selected ancillary exit/
  signal lines. Unknown flags/calls, timestamped, split/resumed, escaped or
  truncated path, descriptor annotation variants and other producer dialects
  are not interpreted. Unsupported records make the view inconclusive, even
  with caller complete attestation. Relative path/dirfd joins describe literal
  spellings only. Mixed PID-prefixed/unprefixed rename traces retain
  literal call counts but suppress all cross-record sync associations. Do not infer recovery, actual file resolution or storage
  durability from these observations.
- The program never prints path spellings, PID, raw syscall strings, buffers,
  core pattern, or address values. It emits anonymous locally enumerated slots,
  aggregate counts, bounded first 200 rows and fixed categories. Signal numbers
  and explicitly requested capability bit numbers are safe numeric facts.
- Exit 0 means a bounded advisory was emitted (or recognized closed output
  pipe), not that evidence is complete or any system is healthy. Malformed
  reports or ordinary I/O failure return 2. Duplicate JSON fields, invalid
  range, duplicate mount ID, overlaps in maps, nonsensical positive syscall
  return greater than requested, and corrupt supported masks are rejected.

## Evidence status

Cross-version fixture tests run all ten source CLI entrypoints and exercise
adverse, ordinary, unsupported/incomplete and malformed controls, no
traceback/path leak, and closed-pipe behavior. Native controlled producer
checks are separate from normal unit tests. Actual Linux self-task status
with blocked pending SIGUSR1, self mountinfo, self maps, self limits and
SQLite 3.55.0 in a disposable local test DB ran successfully; core-pattern
mode was synthetic and host core handler was not inspected. The five fully native-supported route checks use actual local producer data
(signals, capabilities, mounts, maps and SQLite), not user production data.
The core collection route is a native-limits/synthetic-pattern hybrid.

The cloud has strace 6.13 installed but the controlled child launch returned
PTRACE_TRACEME / PTRACE_SETOPTIONS "Operation not permitted". No attempt
was made to bypass that restriction. All four strace routes are therefore
**syntax-fixture tested only**, not independently native-strace verified.
No Windows/macOS native capture was run, no hosted CI or deployment use was
verified. These source previews are not sufficient evidence for a release
readiness or technicality rating.
