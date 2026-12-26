# Why did my build artifact get larger?

Use saved measurements to investigate binary and container-layer growth.
This tool compares three **different kinds of size evidence**, not
interchangeable "download size" measurements. It never opens or executes
binaries, parses ELF/Mach-O/PE, runs build tools, extracts an image, reads
layers, pulls a registry image, or contacts a network.

Try locally generated example reports:

```console
python -m coverwhy_binary_sizes sections examples/binary-sizes/before.size.txt examples/binary-sizes/after.size.txt
python -m coverwhy_binary_sizes symbols examples/binary-sizes/before.nm.txt examples/binary-sizes/after.nm.txt
python -m coverwhy_binary_sizes oci examples/binary-sizes/oci-schema-example.json examples/binary-sizes/oci-candidate-synthetic.json
```

The C fixture was compiled, **not executed**, on Linux with GNU Binutils
2.44. Its buffer grew from 16 to 4,096 bytes; text+data stayed constant,
and the BSS and a uniquely matched symbol grew. The saved nm example rows
only remove trailing padding spaces that GNU prints for missing fields; native
producer tests also use the original untrimmed output. The OCI baseline is a
public valid fixture from [OCI image-spec schema/manifest_test.go](https://github.com/opencontainers/image-spec/blob/main/schema/manifest_test.go)
(source blob `98bd59a7766f08612e0a16178681b27f8ab6c25a`). The candidate is synthetic,
not an image downloaded from a registry.

## Binary sections: GNU size

Export both measurement snapshots yourself using matching tool versions,
architecture, build settings and logical artifact names:

```console
size --format=berkeley --radix=10 app > before.size.txt
# Rebuild using your own normal build workflow; save the second result separately.
size --format=berkeley --radix=10 app > after.size.txt
python -m coverwhy_binary_sizes sections before.size.txt after.size.txt --confirm-comparable --max-text-data-growth 1024 --max-bss-growth 2048
```

The parser accepts the actual GNU Berkeley decimal/hex header and tab-delimited
filename field, validates text + data + BSS against both printed totals, rejects
duplicate names and aggregate/archive-member rows, and uses exact artifact
names. Do not compare independently named before/after files unless the saved
logical names match. GNU SysV/LLVM/GNU variants with different output formats
are unsupported. Text+data is **not** the complete on-disk file; BSS
is uninitialized storage, not downloaded content or directly measured runtime
memory. Reported per-artifact text, data, BSS and totals stay distinct.

## Symbols: GNU nm

```console
nm --format=posix --print-size --radix=d --no-demangle app > before.nm.txt
# After the next build:
nm --format=posix --print-size --radix=d --no-demangle app > after.nm.txt
python -m coverwhy_binary_sizes symbols before.nm.txt after.nm.txt --confirm-comparable --max-symbol-growth 1024
```

One binary's non-demangled POSIX decimal listing, no file/target headings.
Use matching flags. `--size-sort` is compatible with its positive-size rows,
but may omit undefined/unknown/zero-sized records; a missing row does not prove
the symbol is absent. GNU Binutils 2.46 has also been observed to emit a
negative computed boundary-symbol size in this format. A bounded negative
displayed size is counted as unavailable size evidence (with its own count),
not negative bytes, zero size, or a measurable delta. It cannot establish
a complete within-budget result. Pairs require the exact printed name and type; duplicate
pairs are ambiguous, weak/undefined/explicit-zero/unknown-size states are
distinct, and addresses are not used to match snapshots. Reported interval
overlap and same-address-and-size groups are warnings, not verified alias
relationships; relocatable-object offsets may use separate address spaces.
Never sum symbol deltas as unique bytes or attribute section growth to a
symbol solely from the listing.

## OCI manifest descriptors

Export the **single platform image manifest JSON** yourself from existing
build tooling. An OCI image index, attached artifact manifest, SBOM, image
config JSON or archive is not a substitute.

```console
python -m coverwhy_binary_sizes oci before-manifest.json after-manifest.json --confirm-comparable --max-new-layer-bytes 1048576 --max-layer-growth 1048576
```

Recognizes explicit OCI image manifests and Docker schema-2 image manifest
media types. Added/removed/reused digests are matched exactly; duplicate
occurrences are counted separately from unique digest bytes, and contradictory
sizes/media types are rejected. For known gzip/zstd media types the report
shows **compressed descriptor bytes**, recognized uncompressed descriptor
bytes separately, unknown types as unclassified, and config descriptor bytes
separately. It does not verify digests against blobs or estimate network
transfer, local disk/cache usage, unpacked size or application runtime memory.
Cross-manifest type mismatches make the advisory budget unverified.

See the official [OCI manifest](https://github.com/opencontainers/image-spec/blob/main/manifest.md)
and [descriptor](https://github.com/opencontainers/image-spec/blob/main/descriptor.md) definitions.

## Budgets, limits and privacy

The optional growth budgets are integer bytes, specific to each measurement.
User attestation `--confirm-comparable` is not independent proof of matching
builds/scope. Status is unverified without that attestation; insufficient
matched records cannot give a complete within-budget result. An observed
exceedance is just a reported measurement exceeding the chosen threshold.
The CLI returns 0 after a successful analysis even if a budget is exceeded;
invalid inputs return 2. **It is not a merge gate.**

Each saved input is at most 8 MiB; text files at most 100,000 LF/CRLF
records and 64 KiB per record; section list at most 4,096 artifacts, symbol
list at most 50,000 records, manifest at most 4,096 layers, a pre-decode JSON depth of 64, and 250,000
structural punctuation tokens outside quoted strings. Output retains
up to 200 details and counts omitted details. JSON duplicate fields,
unsupported digests, contradictory sizes, links, devices and invalid UTF-8
are rejected. Original names and digest IDs are withheld by default;
`--show-identifiers` explicitly includes them in private output. No raw
binary or source contents, URL, registry credentials or free-form metadata
are reproduced. Review even minimized reports before sharing.
