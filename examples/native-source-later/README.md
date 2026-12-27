# Native saved receipt provenance

Controlled demonstrations only, not outside project evidence or real user
work. Actual native outputs from a disposable Linux Git 2.56.1 synthetic
repository, plus GCC 14.2.0 and GNU readelf on controlled C source.
Three curated Python import sources are explicitly selected text, never
executed or imported.

Exact fixture producer: test_native_source_later.py. Native Git operations
in that test touch only a disposable synthetic repo; GCC compiles to
object files with no linking/execution. Synthetic author fixture@example.invalid;
compiler debug prefix maps to /fixture. These outputs speak only for
the controlled producer versions and selected inputs.

| Receipt | Actual native producer |
|---|---|
| stash-meta.bin | git log -1 -z --format=%H%x00%P stash@{0} |
| stash-index.bin | git diff-tree -r --no-commit-id --name-status -z --no-renames stash@{0}^1 stash@{0}^2 |
| stash-working.bin | git diff-tree -r --no-commit-id --name-status -z --no-renames stash@{0}^2 stash@{0} |
| stash-untracked.bin | git ls-tree -r --name-only -z stash@{0}^3 (explicit third parent; empty receipt if explicitly two-parent stash) |
| merge-meta.bin | git log -1 -z --format=%H%x00%P HEAD (controlled two-parent merge) |
| merge-remerge.bin | git show --remerge-diff --no-color --no-renames --numstat -z --format=%H HEAD |
| macros-before/after.txt | gcc -dM -E sample.c |
| layout-before/after.txt | readelf --debug-dump=info --wide sample.o; GCC compiled with -g and explicit fixture debug prefix mapping |
| stack-before/after.txt | GCC -O3 -fstack-usage -c sample.c -o sample.o produced sample.su |
| vector-before/after.txt | GCC -O3 -fopt-info-vec-all=vector.txt -c sample.c -o sample.o |
| demo-init.py, demo-core.py, demo-client.py | Curated selected Python lexical sources, never executed |

The fixture has one path in both stash tracked layers, a separately
untracked path, and one resolved merge remerge-difference path. The actual
compiler fixtures have changed macro value, named struct size 8→16 bytes
with direct offsets and explicit alignment changing, different stack
estimates, and one matched vectorization location's category multiplicity
changing; other locations are one-sided, so report is limited evidence.
No ABI/runtime stack/performance or actual import correctness claimed.

The producer list is documentation of existing saved outputs and controlled
disposable fixture generation, not instructions to modify a real repo.
The analyzer performs none of those operations and opens no receipt-derived
path. Names in a receipt are private tokens.
