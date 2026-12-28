# Saved lock and metadata examples

- base/candidate.uv.lock: real uv 0.13.15 outputs from a synthetic
  three-package local workspace. Generated with `uv lock --offline --no-build
  --no-cache --no-python-downloads --python <installed Python>`. The second
  changes a transitive local package's version; nothing external was fetched
  or executed.
- npm/package.json and package-lock.json: actual npm 11.21.3 local
  workspace sample, generated with `npm install --package-lock-only --offline
  --ignore-scripts --no-audit --no-fund`.
- base/candidate.Cargo.lock and cargo-metadata.json: explicitly synthetic
  examples following official Cargo lock/metadata formats. Cargo was not
  available. Placeholder source/ID strings are illustrative and are not
  accessed.

See [the lock integrity guide](../../docs/lock-integrity.md) for commands and
interpretation. No actual packages were downloaded, built, installed,
or executed by the diagnostic.
