# Compare data-quality changes between saved CSV exports

Experimental, offline diagnostic. Inspect a single CSV snapshot for data
quality problems or compare two snapshots of the same dataset. It is not a
database engine, ETL tool, spreadsheet evaluator, PII detector, automatic
quality gate, or a population/statistical inference tool.

From this source checkout (no packaging/entry point yet):

```sh
python coverwhy_data_changes.py examples/data-changes/before.csv --schema examples/data-changes/schema.json
python coverwhy_data_changes.py examples/data-changes/before.csv examples/data-changes/after.csv --schema examples/data-changes/schema.json
python coverwhy_data_changes.py examples/data-changes/before.csv examples/data-changes/after.csv --schema examples/data-changes/schema.json --json
```

The example files are synthetic inventory exports created by Python's standard
CSV writer, not reports from an independent user. The comparison shows:

* Six rows become seven. The new snapshot has a duplicate key group involving
  two rows, and a visibly negative inventory quantity violates the declared
  minimum. One missing inventory cell remains, but its observed fraction falls
  from 1/6 to 1/7: the missing count did not change.
* For unique composite keys, there are four matched records, one added, one
  removed and three changed on shared columns. A duplicate key on only one
  side is excluded from both sides' keyed classification; no guessed matching.
* Amounts and numeric statistics use exact decimal arithmetic, including
  half-unit medians. The cost distribution omits the invalid new amount and
  states that it is partial.

## Choose an explicit schema

A UTF-8 JSON object contains a nonempty list of declared columns and an
optional explicit primary key. Example:

```json
{
  "columns": [
    {"name": "item", "type": "string", "required": true},
    {"name": "quantity", "type": "integer", "required": true,
     "min": "0", "max": "1000", "distribution": true, "bins": ["10", "50"]},
    {"name": "active", "type": "boolean", "required": true}
  ],
  "primary_key": ["item"]
}
```

Column names are exact, case-sensitive strings matching decoded CSV headers.
The supported types are:

* `string`: any nonempty text.
* `integer`: optional sign and ASCII integer digits (not decimal or exponent notation).
* `number`: optional sign, finite ASCII decimal and optional exponent with up to
  two exponent digits. Exactly representable in 12 decimal places, magnitude
  at most 10^18. Excess precision or magnitudes are reported as invalid type;
  nothing is rounded to fit.
* `boolean`: exactly `true` or `false`.
* `date`: valid ISO calendar date, exactly YYYY-MM-DD.

An empty decoded cell alone means missing, whether it was quoted or unquoted.
Whitespace, `NULL`, `NA`, and producer-specific null tokens remain literal.
No implicit trimming, case-folding, date coercion, formula evaluation or
numeric normalization of key identities. A missing required cell is counted
separately from an invalid typed cell; a missing entire column is marked
absent and is not treated as a column of zero errors.

Optional inclusive min/max bounds apply to numeric fields only, specified as
decimal strings. Numerical distribution is explicitly opt-in per declared
numeric column. Optional sorted bin boundaries are decimal strings: counts
represent values below the first boundary, each half-open interval
[lower, upper), and values at/above the last boundary. All parseable numeric
values, including out-of-range values, are included. Missing/invalid values
are excluded and their counts are reported. Min/max/median/sum and bins are
suppressed when there are fewer than three parseable values. Sample counts,
sums and differences are exact integer or decimal strings; no binary
floating-point conversion. Three values do not constitute anonymization.

## Correct interpretation

* Header slots are positional: baseline header order, then after-only header
  order, then absent declared columns. Each slot gives the source position(s)
  and schema position so a developer can identify the column locally. Added
  and removed columns, relative order, row-count change, missing counts and
  exact observed missing fraction / fraction difference are separate.
* A primary key can consist of up to eight declared columns. Key values use
  exact decoded text. Missing or invalid key fields exclude the row. Duplicate
  groups on either side exclude every corresponding row from add/remove/match
  assertions. A per-run salted digest is internal only; exact key equality
  checks reject a digest collision rather than asserting a false match.
  Disjoint classes account for every observed row. Absent key columns make
  keyed comparison unavailable, not an empty or all-clean result.
* Matched rows compare exact text in shared columns independent of header order.
  Added or removed columns are not comparable; “equal on shared columns” is
  not full row equality when schemas differ. Typed `1.0` and `1.00` differ as
  text; this is not semantic normalization. Without a declared key, row counts
  and per-column quality are available but keyed changes are not.
* Numeric distribution movement and bin count shifts describe the saved
  parseable values only; a changing row set, missing values, invalid values,
  or different export filters can move those aggregates. The optional
  `--confirm-comparable-scope` records the caller's declaration about the two
  exports; it is not independent confirmation. No causation, significance,
  correlation, or live population accuracy is asserted.

## Privacy and limits

Source paths, headers, identifiers, key hashes, private strings, formula-like
text and raw cells are not rendered, even in errors. Default output contains
only counts, static type labels and ordinal column slots. Explicitly opted-in
numeric aggregates can reveal sensitive numerical information (including
observed extrema) and must be treated as private local output. This tool does
not guarantee anonymization or differential privacy.

Explicit UTF-8 comma-delimited files only (optional UTF-8 BOM; standard
double-quoted fields, doubled quotes, including multiline values). Malformed
CSV, duplicate or blank headers, NULs and ragged rows abort without partial
results. No delimiter sniffing, other encodings, compressed input, spreadsheets
or schema inference. Each CSV is limited to 8 MiB, 100,000 data rows, 128
columns, one million cells including headers, and 65,536 characters per cell;
header names max 256 characters. The schema is limited to 128 KiB, 128
columns and 20 numeric bin boundaries per column. These limits bound resource
use; the analyzer holds bounded decoded rows in memory. The file argument
`-` accepts one explicitly piped stdin input, including schema if selected.
Explicit paths are regular files (not link/device paths), and no external
requests or commands are issued. No source file is rewritten.

Exit code 0 means the report was produced, not that the data is healthy;
malformed input or ordinary output errors return 2. No default or optional
data gate. The program does not write any reports or data files: use your
shell to save output locally if appropriate.

Tests cover standard CSV producer roundtrips (including randomized quotes and
multiline fields), 20,000-row synthetic exports, extreme exact decimals,
missing-rate counterexample, duplicate-key accounting on 100 random pairs,
composite keys, malformed inputs, cap checks, privacy canaries, explicit
stdin and output failures. They do not establish real-user adoption or
compatibility with untested exporter dialects.
