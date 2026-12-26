# Native synthetic distribution samples

These tiny wheel and npm tar fixtures were generated from local synthetic
packages, not a user's production release. Wheels use local setuptools
84.2.1 and build 1.6.1 (`python -m build --wheel --no-isolation`,
`PIP_NO_INDEX=1`); npm tarballs use `npm pack --offline --ignore-scripts
--no-audit --no-fund`. The candidate npm prepare command would fail if
executed; pack success confirms it was ignored. No dependencies were
installed or downloaded. The analyzer does not run any of these tools.

The candidate wheel adds one regular file and changes source, Requires-Python
and Requires-Dist records; both wheels have matching non-self RECORD members.
The candidate npm package changes its source and package.json declarations.
The candidate.expected.json is an exact expected regular-file inventory
independently generated from the candidate wheel using stdlib zipfile and
SHA-256.

See [the package artifact guide](../../docs/package-artifacts.md) for commands,
scope limits and output privacy.
