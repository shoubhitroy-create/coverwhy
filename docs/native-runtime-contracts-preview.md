# Additional native runtime contract witnesses (isolated source preview)

This additive module provides **six proposed native-evidence developer
decisions**. It is separate from the earlier native runtime witness module and
from generic saved source, process counter, CI/job, data, and certificate
lifecycle comparisons. These commands read caller-selected already-saved
files using the same shared evidence reader; they never attach to a process,
resolve a namespace link, execute an operating-system command, open an SQLite
database, read certificate/key files mentioned in evidence, or perform network
requests. Run from this source checkout. It is not an installed console
entrypoint or released feature.

## Examples

```sh
python -m coverwhy_native_runtime_contracts --help
python -m coverwhy_native_runtime_contracts native-fd-mode-contract examples/native-runtime-contracts/fdinfo.txt --asm-generic-abi --access write_only --append yes --nonblocking yes
python -m coverwhy_native_runtime_contracts native-epoll-interest-contract examples/native-runtime-contracts/epoll.txt --target-fd 7 --require read --require write --complete-epoll-capture
python -m coverwhy_native_runtime_contracts native-namespace-membership examples/native-runtime-contracts/namespaces-a.txt examples/native-runtime-contracts/namespaces-b.txt --same-boot-overlap
python -m coverwhy_native_runtime_contracts native-namespace-id-range-translation examples/native-runtime-contracts/id-map.txt --map-kind uid --direction inside_to_recorded_outside --id 999 --id 1000 --complete-map
python -m coverwhy_native_runtime_contracts native-sqlite-structural-integrity examples/native-runtime-contracts/sqlite-integrity.json --method integrity_check --complete-result
python -m coverwhy_native_runtime_contracts native-openssl-chain-verification examples/native-runtime-contracts/verify.txt --recorded-exit-code 2 --single-complete-verification
```

All shipped examples are synthetic, not independent user's data or proof of
production adoption. The route count and candidate problem distinctions
are reviewable; the number of broad product problem groups remains editorial.

| Route | Distinct developer decision | Accepted native receipt shape and limitations |
| --- | --- | --- |
| native-fd-mode-contract | Is the **observed descriptor**, not an open-call source declaration, using required append, access, nonblocking or close-on-exec flags? | Linux proc fdinfo text. Explicit `--asm-generic-abi` attests source ABI's flag definitions (Linux UAPI asm-generic/fcntl.h; not inferred from analyzer host). Compare at least one explicit expectation. O_PATH distinguished. Position is a recorded numeric value, may be an opaque cookie, not necessarily bytes. No ID/ownership/current access proof. |
| native-epoll-interest-contract | Did the selected numeric target spelling have the intended epoll **interest mask**, rather than just appear as an open handle? | Saved Linux epoll fdinfo single-line tfd/events/data/pos/ino/sdev UAPI-shaped records; require/forbid read, write, peer_half_close, one_shot or edge_triggered. Multiple identical tfd spellings can refer to different open file descriptions and remain ambiguous. Complete epoll capture must be attested before interpreting absence or mask match. ERR/HUP always-reported interests are not user contract choices. No readiness/callback/delivery proof. |
| native-namespace-membership | Do two selected process-context observations record the same or different namespace identities by each literal kind? | Each line is the caller's explicit kind label, a tab, and the existing proc namespace readlink output, e.g. `mnt<TAB>mnt:[123]`. pid_for_children/time_for_children retain distinct labels although native readlink uses pid/time prefixes. Require same kernel boot and overlapping namespace lifetimes attestation; otherwise identity comparisons are null even for equal numerals. Missing kinds remain unreviewed. No inferred isolation, privilege or resource visibility. |
| native-namespace-id-range-translation | How does a chosen numeric ID map through kernel namespace **ranges**, including gaps/off-by-one endpoints, rather than a generic ID lookup? | Saved /proc process uid_map or gid_map rows of three decimal integers. Inside/outside columns, positive half-open range length, no overlap on either axis, all-ones UID/GID reserved. The outside column's interpretation depends on capture context as specified by Linux; do not assume it refers universally to the host. Choose one mapping direction. Only full-map attestation supports unmapped absence. Default uses query slots, no numeric input/translated ID printed. Explicit `--show-numeric-translation` opts into local numeric output. |
| native-sqlite-structural-integrity | Did SQLite's recorded native structural checking return its sole literal `ok` result, or issue rows even when schema/foreign reference checks elsewhere were quiet? | Saved JSON row array from SQLite's actual chosen integrity_check or quick_check one-column result; method required, no cross-method inference. An incomplete/empty/mixed result cannot establish a clean check. Native issue text withheld. quick_check performs less work; neither is current database integrity, foreign key, app invariant or crash-durability assurance. Capturing a live SQLite report is done by caller, not analyzer. |
| native-openssl-chain-verification | Did a recorded offline OpenSSL **trust path verifier** actually accept the selected certificate under its supplied trust context, or report path/trust errors? | Saved one-exact-certificate OpenSSL 3.x verifier outputs (simple `: OK`, `error N at D depth lookup: ...`, `error ...: verification failed`) plus explicit process exit code. Caller attests one complete offline invocation. Mixed OK/failure, other unknown invocation shape and unsuccessful exit without verifier records remain inconclusive. Decode recorded numeric errors/depth and fixed categories from OpenSSL X509_V_ERR codes (local x509_vfy.h); no new chain/signature validation, current time, hostname, policy, online status or actual CA identity proof. |

## Scope, privacy and output

- Native text is a strict bounded UTF-8 subset, up to 4 MiB / 100,000 rows /
  8,192 characters per row. OpenSSL diagnostic output is not executed or
  interpreted as an instruction. SQLite JSON supports an array of at most
  10,000 rows; duplicate object keys, wrong types and unsupported method
  shape are rejected. IDs, offsets and mask fields retain exact bounded
  integer arithmetic; namespace ranges never include reserved all-ones ID.
- The same anchored evidence IO file/path and stdout boundary
  is used. No traversal, hardlink, symlink, arbitrary file discovery,
  underlying report-side file opens or ordinary output-failure-to-success.
- Reports with `observed` contain supported recorded evidence, never
  automatic gate approval or a system-health verdict. Scope flags are
  caller attestations, not trusted verification by the tool.
- Subject names, certificate paths, descriptor numbers/annotations, namespace
  IDs, DB messages, path spellings and input filenames are not output.
  Explicit ID-translation reveal opts into numeric IDs only for that route.
  Large integer metrics outside JavaScript's inclusive safe range are
  represented as exact decimal strings; bool/ordinary ints retain types.
- The module shares the prior witness schema
  `coverwhy-native-runtime-v1` and separate route IDs, not a shared launcher
  edit. Exit 0 means advisory output emitted, not successful health/gate.
  Exit 2 means malformed/unsupported selected file or ordinary output error;
  supported partial receipts preserve uncertainty.

## Validation scope

All six direct source CLI routes have explicit matching, adverse, missing
or ambiguous evidence, malformed and nonleaking fixture controls. Tests
are ordinary offline tests; native controlled producer checks are separate.
Actual local Linux checks exercised self-owned FD flags (including a
mismatching expectation), epoll read/edge subscription (write absent), own
six namespace link IDs captured twice (actual differing namespace is
synthetic only; no namespace setup), actual own uid_map/gid_map half-open
endpoints, SQLite 3.55.0 healthy vs a deliberately invalid CHECK constraint
in a disposable database, and local OpenSSL 3.5.10 trust result with matching
vs unrelated temporary self-signed trust anchor (private keys and temporary
DB removed; no network). This does not establish native Windows/macOS
producer compatibility, hosted CI, actual application or customer behavior,
real deployment readiness, a technicality score or adoption.
