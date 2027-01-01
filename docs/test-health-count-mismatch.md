# Inspect JUnit count mismatches without guessing missing tests

Some exporters report aggregate test counts that do not correspond one-to-one
to the available testcase elements. The retained native pytest 9.2.0
subtest example declares five tests but records two parent testcases in each
report. The candidate parent `test_s` failed whereas its baseline record
passed; the report does not expose enough individual subtest identities to
recover their outcomes.

The private candidate adds an explicit diagnostic option to the strict two-file
command:

```sh
coverwhy-tests baseline.xml candidate.xml --comparable --fail-on-regression --explain-count-mismatch --json
```

From a source checkout, substitute `python testhealth.py` for `coverwhy-tests`.

It uses the recorded testcase rows and includes the number of containers
whose declared counts conflict with those rows and up to 20 examples of
declared versus recorded testcase totals. Nested container examples overlap
and **must not be summed**. The option covers count inconsistencies only;
it does not skip other report interpretation errors or guess hidden subtest
identities. Repeated identities retain existing ambiguity handling.

- In a mismatched report, the strict command exits 2 even without a requested
  gate, but now produces the observed results and explicit uncertainty.
- A requested gate cannot return success for these incomplete observations.
- Matching reports retain normal strict results; the regular strict command
  without this option retains its current rejection behavior.
- Advisory `coverwhy-tests compare` remains unchanged and already reports
  the observed parent test result alongside its incompleteness warning.

Compare the original runner logs or use a producer/exporter that records
individual test identities if those distinctions are needed. Matching parent
records are not evidence of comparable individual subtest execution.
