# Controlled documentation evidence fixtures

Run the three saved-input workflows in the [preview guide](../../docs/documentation-evidence-preview.md).

`create_examples.py` reproduces the eight small fixtures from fixed synthetic
scenarios. Local HTML anchor and local file observations are inspected
inside a contained temporary fixture directory; external HTTP status/redirect
observations and snippet outcomes are explicitly simulated. Implementation
command/option inventory is obtained from locally declared toy argparse
metadata, not user code or a running help command. Snippet fingerprints
hash literal toy text; snippets are not executed.

Run the fixture generator only if intentionally regenerating these example
files; it does not inspect other documents or contact any websites. The
regular diagnostic never generates or modifies inputs. The checked-in
fixtures are not native checker exports, independent user evidence or
successful real deployment validation.
