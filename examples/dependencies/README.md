# Dependency snapshot samples

These tiny synthetic snapshots were produced locally using npm 11.21.3
(`npm install --package-lock-only --lockfile-version=2/3 --offline --ignore-scripts --no-audit --no-fund`)
with only a local workspace. No registry access or scripts were needed.
The linked workspace changes version from 1.0.0 to 1.1.0; the root gains a
development declaration for it.

The Python snapshots are actual `pip freeze --all --path <explicit fixture>`
output, using three synthetic `.dist-info/METADATA` records in isolated
temporary fixture directories. No dependencies were installed or executed.
They demonstrate one upgrade and one addition.

See [the dependency change guide](../../docs/dependency-changes.md) for local
commands and interpretation limits.
