# Recorded example provenance

These files are safe disposable synthetic-repository examples; not public
project incidents, security credentials, real user records, or independent
adoption. The Git-shaped examples were captured from actual local **Git
2.56.1 on Linux**, with network disabled by workflow (no remote configured
or invoked), synthetic identity fixture@example.invalid, deterministic
2020 commit timestamps, signing disabled, and isolated Git configuration.
The local test independently recreates the producer flow, then exercises
the real standalone analyzer on captured output.

| Example | Native producing command or synthetic source |
|---|---|
| range-series.txt | git range-diff --no-color --no-patch base..old base..new |
| bisect.txt | git bisect log, from a temporary plain good/bad session only |
| blame-before.txt, blame-after.txt | git blame --line-porcelain --no-abbrev revision -- a.txt |
| cochange-history.bin | git log -z --format=%H --numstat --no-renames HEAD |
| cochange-focus.bin | git diff --name-only -z base new |
| objects-before.txt, objects-after.txt | git count-objects -v |
| integrity.txt | git fsck --full --no-progress (native exit 0; synthetic dangling blob) |
| commit-receipts.bin | git log -z --format=%H%x00%G?%x00%(trailers:key=Signed-off-by,valueonly,separator=%x1f) — one deliberately synthetic trailer in this fixture, no actual legal certification |
| refs.txt | git show-ref (tag and branch with same shorthand in disposable repo) |
| owners.txt, changed-paths.bin | Curated supported ownership example and byte-exact synthetic changed path names |
| grammar-before.py, grammar-after.py | Minimal curated Python source grammar examples, never executed |

The analyzer never invokes these producer commands, never repairs/changes
Git state, and cannot verify the producer or caller's scope attestation.
