# Saved result demos

These are local **synthetic** examples, not independent user reports.

* `coverage-result.json`: actual coverage CLI output from the checkout's
  bundled synthetic `examples/base.out` and `examples/head.out`, with
  `--explain --json`. The result has 8 covered units in both reports;
  measured units fall from 20 to 10. The ratio rises without an increase
  in covered units.
* `pr-health-result.json`: a copy of the PR-health producer's local
  `examples/pr-health/summary.json` fixture at exact producer commit
  `709465666f0f6c4bdfce169198df2b9b367bcf7e`, made from saved synthetic and
  native-generated demonstration reports. The producer expects one extra
  report not supplied; the 13 rows include 11 review observations, one
  needs-evidence row and one missing row. The examples do not represent
  a single real PR, common scope is not attested, and none is adoption.

In the Extension Development Host, use **CoverWhy: Review Existing
Diagnostic JSON** to select either file. This imports the known JSON shape
without launching any backend. The same bounded projection can be tried
using Node alone:

```sh
node examples/demo.js coverage
node examples/demo.js pr-health
```

Demo summaries are fixed observations from real saved output, not promises
about arbitrary reports or a passing release.
