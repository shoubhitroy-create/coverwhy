# Explicit offline evidence input/output boundary (preview integration)

New specialist preview modules may use the shared helper
`coverwhy_evidence_io.read_selected_bytes(path, limit)`. It accepts an
explicit selected local regular file with an existing anchored parent
directory handle and a bounded byte count; it does not discover or resolve
other input files. Callers retain their format-specific parsing and report
limits. Two explicit inputs can be read independently with
`read_selected_pair`; that is not an atomic snapshot of both files.

Inputs with parent traversal, URLs/network paths, device/extended Windows
names, drive-relative/alternate stream paths, private path names or
ancestors, final/ancestor links/reparse points, hardlinks, special files
or a changing read are rejected. The helper uses the existing workspace
safeio protected handles, not a new path resolver. A native Windows drive
classification rejects mapped remote/unknown drive roots before opening a
directory. Ordinary safe relative paths and drive-absolute local paths
are supported. POSIX filesystem mount provenance is not attested. Linux,
Windows and macOS results must be recorded independently; native host and
symlink availability can differ. Inputs should be curated non-sensitive
receipts (or explicitly selected local source data) placed in an ordinary
unlinked local directory. No raw paths or OS error text appear in boundary
errors. The helper does not read active credentials, import source or
execute commands.

`emit_stdout` emits an already reviewed and redacted text projection,
with a strict UTF-8 projection byte cap (including the output terminator).
Actual stream encoding and platform newline translation may differ; this is
not a claim that every configured terminal emits that exact number of bytes.
It flushes before shutdown and uses the existing
stdout quarantine for actual closed pipes. Other output errors return 2
with a fixed message. `EvidenceArgumentParser` uses a static invalid
argument message and the same protected help output. This is an I/O
boundary, not a generic redactor or analyzer: each report schema retains
its explicit privacy, uncertainty, count, format and advisory rules.

These are additive source helpers for a separately reviewed preview
integration; no change to the current production commands, release
metadata, workspace policy or artifact publisher.
