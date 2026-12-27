# Five first runtime demonstrations (local preview)

Start with the ordinary CoverWhy coverage/JUnit workflow if your problem is a
failing test or surprising coverage percentage. These five saved-runtime
diagnostics are a **separate local experimental path**, for developers who
already have one of these specific problems. This guide is tested against the
isolated combined candidate `48cff53` (tree `93213688`), not a claim that
these commands exist on public PyPI or work natively on every OS. No new
selector, feature, release, or adoption count is added by this document.

Run from that reviewed source checkout. The blocks below use Bash and Python
3.9+; on Windows a Python script containing the same code is possible, but the
native Linux examples require Linux procfs, and native Windows/macOS behavior
of this preview is not established. OpenSSL is an optional **producer** for
one demonstration, not a runtime dependency of the analyzer. Do not install
software or change privileges just to replay these examples.

**Ranked by practical first-trial usefulness (not measured demand):**

1. SQLite structural integrity: a real recorded database check disagrees
   with the assumption that the database is fine.
2. OpenSSL offline trust-path verification: why a particular local certificate
   was rejected with a specified trust anchor.
3. Linux file-descriptor flag contract: an application opened a file with
   append/nonblocking settings different from the intended ones.
4. Linux signal pending/block evidence: a task has a pending signal masked
   on that thread, useful in shutdown/debugging.
5. Linux namespace ID-range translation: a rootless/container developer
   wants to understand a recorded UID mapping, not guess host ownership.

Each block creates only disposable **synthetic/self-owned** inputs and
explicitly invokes the selected offline analyzer. Temporary files are cleaned
up by Python; no operation touches your repository, live application DB,
real credentials, external certificate, other process, or network. The
structured output remains advisory even when a check has an observation.
Exit 0 means the report was emitted, not that a system or merge gate passed.
Do not publish saved evidence or even aggregate reports without inspecting
them; numeric facts can be private.

### Fastest zero-capture replay

Before trying any producer, choose **one** checked-in synthetic example.
Run this from the same reviewed checkout; these examples already contain
the proper selected evidence and attestation for that fixture. You should
not copy scope flags onto arbitrary real reports.

```text
python -m coverwhy_platform native-runtime-contracts native-sqlite-structural-integrity examples/native-runtime-contracts/sqlite-integrity.json --method integrity_check --complete-result
python -m coverwhy_platform native-runtime-contracts native-openssl-chain-verification examples/native-runtime-contracts/verify.txt --recorded-exit-code 2 --single-complete-verification
python -m coverwhy_platform native-runtime-contracts native-fd-mode-contract examples/native-runtime-contracts/fdinfo.txt --asm-generic-abi --nonblocking yes
python -m coverwhy_platform native-runtime signal-delivery-evidence examples/native-runtime/status.txt
python -m coverwhy_platform native-runtime-contracts native-namespace-id-range-translation examples/native-runtime-contracts/id-map.txt --map-kind uid --direction inside_to_recorded_outside --id 999 --id 1000 --complete-map
```

Below, each longer copy-ready block creates a fresh actual controlled
producer receipt and runs the corresponding analyzer. The recipes are
independent; no prior block is required.

## 1. SQLite structural integrity: healthy receipt versus issue rows

This demonstrates the native SQLite integrity_check result schema using the
standard-library SQLite producer. The deliberately invalid CHECK row exists
**only in an in-memory disposable database**. This is not disk corruption,
not permission to make an invalid row in your project, and not foreign-key or
application validation.

Copy this whole block into a trusted checkout shell:

```sh
python -B - <<'PY'
import json, sqlite3, subprocess, sys, tempfile
from pathlib import Path

with tempfile.TemporaryDirectory(prefix="cw-integrity-demo-") as tmp:
    db = sqlite3.connect(":memory:")
    try:
        db.execute("CREATE TABLE demo (n INTEGER CHECK (n > 0))")
        db.execute("INSERT INTO demo VALUES (1)")
        db.commit()

        def report(label):
            cursor = db.execute("PRAGMA integrity_check")
            columns = [column[0] for column in cursor.description]
            rows = [dict(zip(columns, row)) for row in cursor.fetchall()]
            receipt = Path(tmp) / (label + ".json")
            receipt.write_text(json.dumps(rows), encoding="utf-8")
            print(label, flush=True)
            subprocess.run([
                sys.executable, "-B", "-m", "coverwhy_platform",
                "native-runtime-contracts", "native-sqlite-structural-integrity",
                str(receipt), "--method", "integrity_check", "--complete-result",
            ], check=True)

        report("clean")
        # Deliberately introduce a CHECK violation in this disposable DB only.
        db.execute("PRAGMA ignore_check_constraints=ON")
        db.execute("INSERT INTO demo VALUES (-1)")
        db.commit()
        db.execute("PRAGMA ignore_check_constraints=OFF")
        report("deliberate-check-violation")
    finally:
        db.close()
PY
```

Look for `recorded_result_category`: `recorded_ok` on the first and
`recorded_issue_rows` on the second. The detailed native issue message
is not printed by the analyzer. This is a useful diagnostic of the saved
receipt, not a fresh database verification or a guarantee about the
database after that capture.

**For your own project:** use an already saved result or deliberately prepared
consistent, nonsecret database copy. Preserve the actual selected integrity
query's result rows as a JSON array (one key `integrity_check`, or
`quick_check` if that is what was run, per row). Tell the analyzer the exact
method. Only attest complete-result if the selected query actually returned
its entire result. A plain message, DB file, partial log, or foreign-key
check is not this schema. Don't run mutating database operations or an
expensive check against an active production DB merely to generate a demo.

## 2. OpenSSL: recorded offline trust-path result

This example creates two short-lived synthetic self-signed certificates and
temporary keys, verifies the first against itself and then an unrelated
trust anchor, and keeps only the local recorded output inside the temporary
directory. It does not connect to a server, check online revocation, inspect
a real key, or use browser trust stores. Requires a trusted existing
OpenSSL 3.x executable. If absent or unsupported, skip the demonstration.

```sh
python -B - <<'PY'
import shutil, subprocess, sys, tempfile
from pathlib import Path

ssl = shutil.which("openssl")
if not ssl:
    raise SystemExit("Skip: requires an existing trusted OpenSSL 3.x.")

with tempfile.TemporaryDirectory(prefix="cw-trust-demo-") as tmp:
    root = Path(tmp)
    for name in ("own", "other"):
        generated = subprocess.run([
            ssl, "req", "-x509", "-newkey", "rsa:2048", "-nodes", "-days", "1",
            "-subj", "/CN=coverwhy-demo-" + name,
            "-keyout", str(root / (name + ".key")),
            "-out", str(root / (name + ".pem")),
        ], capture_output=True, timeout=30)
        if generated.returncode != 0:
            raise SystemExit("Skip: controlled certificate generation failed.")

    for name in ("own", "other"):
        verified = subprocess.run([
            ssl, "verify", "-no-CApath", "-no-CAstore",
            "-CAfile", str(root / (name + ".pem")), str(root / "own.pem"),
        ], capture_output=True, timeout=15)
        if not 0 <= verified.returncode <= 255:
            raise SystemExit("Skip: no ordinary verifier exit status.")
        if name == "own" and verified.returncode != 0:
            raise SystemExit("Skip: local OpenSSL verification setup unsupported.")
        receipt = root / (name + ".txt")
        receipt.write_bytes(verified.stdout + verified.stderr)
        print("Trust anchor:", name, flush=True)
        subprocess.run([
            sys.executable, "-B", "-m", "coverwhy_platform",
            "native-runtime-contracts", "native-openssl-chain-verification",
            str(receipt), "--recorded-exit-code", str(verified.returncode),
            "--single-complete-verification",
        ], check=True)
PY
```

Look for `result_category`: `recorded_ok` and
`recorded_verifier_error`, with recorded numeric verifier error depth/code
on the latter. That is a recorded local verifier outcome, not a new
certificate, trust-policy, hostname or signature check by CoverWhy. The
producer's exit status must be preserved, even on expected failure.

**For your own project:** capture stdout/stderr and the actual exit status of
one existing offline verifier invocation over explicitly chosen owned
certificate/trust-anchor inputs. The analyzer doesn't need private keys.
Never send logs that might expose identity details or actual secrets.
A saved handshake log, multiple-cert batch invocation or arbitrary
stderr is not a verified single-certificate result.

## 3. Linux: file-descriptor access and nonblocking settings

This opens a new disposable file in the **same demonstration process**,
captures only the necessary fdinfo fields, and compares them with a declared
expectation. It doesn't touch another process's files. The producer checks
its native ABI flag constants before attesting the supported generic Linux
flag layout.

```sh
python -B - <<'PY'
import os, subprocess, sys, tempfile
from pathlib import Path

if not sys.platform.startswith("linux"):
    raise SystemExit("Skip: Linux procfs producer required.")
abi = {"O_ACCMODE": 3, "O_APPEND": 0o2000, "O_NONBLOCK": 0o4000,
       "O_CLOEXEC": 0o2000000, "O_PATH": 0o10000000}
if any(getattr(os, name, None) != value for name, value in abi.items()):
    raise SystemExit("Skip: source ABI flags are not this supported layout.")

with tempfile.TemporaryDirectory(prefix="cw-fd-demo-") as tmp:
    root = Path(tmp)
    fd = os.open(root / "demo.txt", os.O_CREAT | os.O_WRONLY | os.O_APPEND, 0o600)
    try:
        raw = Path("/proc/self/fdinfo/" + str(fd)).read_bytes()
        selected = [line for line in raw.splitlines()
                    if line.split(b":", 1)[0] in (b"pos", b"flags")]
        receipt = root / "fdinfo.txt"
        receipt.write_bytes(b"\n".join(selected) + b"\n")
    finally:
        os.close(fd)
    subprocess.run([
        sys.executable, "-B", "-m", "coverwhy_platform",
        "native-runtime-contracts", "native-fd-mode-contract", str(receipt),
        "--asm-generic-abi", "--access", "write_only", "--append", "yes",
        "--nonblocking", "yes",
    ], check=True)
PY
```

Look for one `mismatching_expectation_count`: the example's actual descriptor
has append but not nonblocking set. The captured numeric position is not
necessarily a byte offset (some FD kinds use opaque positions). A recorded
flag isn't proof a particular operation succeeded or is authorized.

**For your own project:** you must know the actual descriptor number and
which producer ABI generated the saved evidence. In a controlled test you
own, capture the descriptor's fdinfo while it is still valid; selecting only
`pos` and `flags` reduces irrelevant information. Don't scan unrelated
processes, output descriptor annotations, or guess a requirement from an
error alone. High-level frameworks may hide their descriptor/epoll objects,
making this diagnostic unsuitable without your own existing instrumentation.

## 4. Linux: pending signal blocked in the current task

The test process blocks SIGUSR1, sends it to **itself only**, captures only
five signal mask fields and consumes the pending signal before restoring its
original mask. No user's app, PID or process group is signalled. Skip unless
Linux and the required Python signal APIs are available.

```sh
python -B - <<'PY'
import os, signal, subprocess, sys, tempfile
from pathlib import Path

if not sys.platform.startswith("linux") or not hasattr(signal, "pthread_sigmask"):
    raise SystemExit("Skip: Linux task status and signal APIs required.")

with tempfile.TemporaryDirectory(prefix="cw-signal-demo-") as tmp:
    receipt = Path(tmp) / "signals.txt"
    wanted = {b"SigPnd", b"ShdPnd", b"SigBlk", b"SigIgn", b"SigCgt"}
    sig = signal.SIGUSR1
    previous = signal.pthread_sigmask(signal.SIG_BLOCK, {sig})
    try:
        os.kill(os.getpid(), sig)
        raw = Path("/proc/self/status").read_bytes()
        selected = [line for line in raw.splitlines()
                    if line.split(b":", 1)[0] in wanted]
        receipt.write_bytes(b"\n".join(selected) + b"\n")
    finally:
        if sig in signal.sigpending():
            signal.sigwait({sig})
        signal.pthread_sigmask(signal.SIG_SETMASK, previous)
    subprocess.run([
        sys.executable, "-B", "-m", "coverwhy_platform", "native-runtime",
        "signal-delivery-evidence", str(receipt),
    ], check=True)
PY
```

Look for a nonempty `shared_pending_blocked_here` list: the signal was
process-directed and blocked on this captured thread. Signal numbers are
recorded bit numbers plus one, not guessed architecture names. It does
not prove every thread blocks it, explain a shutdown failure, or establish
delivery history.

**For your own project:** if you already have a controlled task/process
status receipt from a failing owned test, select the five mask fields and
preserve the exact capture context. The analyzer does not enumerate tasks,
attach to PID, send signals or identify a blocking thread in a different
capture. Do not send a signal to a real app merely to create evidence.

## 5. Linux: explicit namespace UID range translation

Read only the demonstration process's current UID map and ask whether the
last literal inside-ID of its first observed range maps. Default output
doesn't print either the input numeric ID or the translation. No container
is created, privilege changed, or host owner inferred.

```sh
python -B - <<'PY'
import subprocess, sys, tempfile
from pathlib import Path

if not sys.platform.startswith("linux"):
    raise SystemExit("Skip: Linux namespace map producer required.")

raw = Path("/proc/self/uid_map").read_bytes()
if not raw.strip():
    raise SystemExit("Skip: no mappings recorded in this context.")
inside, outside, count = map(int, raw.splitlines()[0].split())
query = inside + count - 1
with tempfile.TemporaryDirectory(prefix="cw-uid-demo-") as tmp:
    receipt = Path(tmp) / "uid-map.txt"
    receipt.write_bytes(raw)
    subprocess.run([
        sys.executable, "-B", "-m", "coverwhy_platform",
        "native-runtime-contracts", "native-namespace-id-range-translation",
        str(receipt), "--map-kind", "uid", "--direction",
        "inside_to_recorded_outside", "--id", str(query), "--complete-map",
    ], check=True)
PY
```

Look for `mapped_in_observed_records: true` for the selected literal
half-open range endpoint, and no raw numeric input/translated ID in the
query row. If you need the numeric mapping locally, append the explicit
`--show-numeric-translation` flag yourself; do not share that output without
review. The recorded outside column has the kernel's capture-context
interpretation, **not universally the host UID**.

**For your own project:** select an existing complete uid_map/gid_map receipt
from the exact intended context and choose the actual numeric ID to review.
If you exported only certain rows, omit complete-map; unmapped absence then
remains unknown. Do not infer file permission, ownership, privilege, or
current namespace membership from this result.

## When not to recommend a first-time recipe

- The four native strace syntax routes (open lookup, positive short I/O,
  child wait, rename sync) remain fixture-only in this executor. Its controlled
  ptrace launch was denied; **no tracing bypass or retry** is suggested.
  They may help a developer who independently already has the exact saved
  projection, but there is no automatic acquisition/verified native walkthrough.
- SQLite WAL checkpoint progress expects a saved busy/log/checkpointed
  result. **A checkpoint is an operation that can change database state**;
  use an existing deliberately recorded result, not a live checkpoint run
  merely for discovery. It is not the SQLite structural-integrity schema
  above, nor the separate SQLite pages/freelist receipt in the interop lane.
- Mountinfo and virtual-address aperture need exact selected context, sometimes
  addresses/device names or mount topology that the developer should not
  disclose. A literal gap isn't allocatability, and stack topology isn't
  effective mount resolution. No naive live system-wide collection recipe.
- Epoll interest requires knowing one actual target descriptor and a
  complete selected epoll capture, not guesswork from hidden event-loop
  internals. Namespace membership comparison additionally needs actual
  same-boot, overlapping namespace lifetimes; do not attest based on two
  arbitrary files. Capability-bit expectations must come from the actual
  declared operation/ABI; never try to change privileges just to get a result.
- Core collection review uses a saved limits receipt and separately selected
  pattern. Core dumps/handler configuration can be highly sensitive. Do
  not collect or expose core dumps, run crash-inducing code, or change
  system settings for this demonstration.
- Unsupported producer versions, unusual OS ABIs, incomplete receipts or
  absent context should remain unknown/unsupported, not a false clean
  result. If the first trial requires a new exporter or privileged probe,
  use an existing useful core workflow or stop rather than invent evidence.

These are local controlled capture demonstrations, not automatic production
capture adapters, real user tests or integration gates. The exact receipt
fields and limitations are in the native-runtime and runtime-contract guides.

### Replay evidence

The five complete shell blocks and all five zero-capture commands were run
verbatim from the exact reviewed local combined checkout on Linux CPython
3.9.25, 3.12.16 and 3.13.5. Each controlled producer returned the expected
recorded advisory result (including the deliberate CHECK anomaly, unrelated
trust anchor, FD setting mismatch, pending blocked signal and mapped UID
query). Audit verified no temporary input path, synthetic certificate
subject/key path, raw SQLite issue message, proc file path or raw ID
translation appeared in these default reports. The checker's own expected
results are not an application's correctness test or a user trial.
