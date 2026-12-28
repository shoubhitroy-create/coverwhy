# Saved checker union: real local reports

These files were generated on the accompanying self-authored Python sources
with Ruff 0.17.8 (isolated F rules, no cache) and Pyflakes 3.2.0. The original
producer paths are retained, and the explicit original report root is
`/tmp/cw-quality-union-native`. The controlled patch adds both candidate files.

- `ruff check --isolated --no-cache --select F --output-format json app.py clean.py`
- The same command with only `app.py` or `clean.py` produced the respective
  separate saved reports.
- `ruff check --isolated --no-cache --select F --output-format sarif app.py clean.py`
- `pyflakes app.py clean.py`

Both checkers identify two problems on distinct changed lines. Ruff's two-file
JSON and app-only JSON contain the same two observations and are deduplicated
in the same-tool compatible union. The clean-only report binds an attested
explicit clean-file inventory. Combining Ruff and Pyflakes preserves four
tool-specific findings but a union of two affected lines (three of five
attested clean). The Ruff JSON+SARIF pair is deliberately incomplete because
report formats and coordinate/severity semantics are not assumed equivalent.

The tests provide a fixture-local common revision/configuration attestation;
these receipts bind the exact input bytes and caller-selected file inventories,
not independently authenticated analyses or a real upstream Git revision.
