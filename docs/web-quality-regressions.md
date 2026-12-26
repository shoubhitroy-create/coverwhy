# Compare saved accessibility and web-experience observations

Use these offline diagnostics when a web page release changed an accessibility
report or a lab-performance measurement. The tool reads only two explicitly
saved report JSONs. It does not load a URL, run a scan, evaluate DOM selectors,
reconstruct a page, rerun a benchmark, recommend legal compliance, or enforce a
merge gate.

## axe-core: what happened to automated accessibility findings?

    python -m coverwhy_web_quality axe before.json after.json
    python -m coverwhy_web_quality axe before.json after.json --confirm-comparable --max-new-violations 0 --json

Save axe-core 4.x structured v1/v2 results from matching page states and scan contexts.
All four outcome arrays must be present: violations, passes, incomplete and
inapplicable. Each record has a reported rule ID, tags, impact and node list.
Literal target arrays preserve recorded frame/shadow path structure without
selecting any element. Duplicate node identities, or unmatched targets on
both sides of the same rule, are ambiguous. A matched target may acquire or
lose a recorded violation; missing observations are not proof of a fix.
Passes, incomplete manual-review observations, and inapplicability are not
combined into a clean outcome.

Rule outcome and node occurrence summaries remain separate. Explicit reported
impact and the fixed known WCAG/category tag vocabulary are counted only from
reported observations. Tags may overlap: they are not WCAG criterion coverage
or legal conformance scores.

Exact recorded engine version, page URL, runner, environment and toolOptions
must agree to compare node identities. Matching metadata is not proof of
identical DOM state or scan scope. Removed/added reported rules, truncated
resultTypes, missing metadata, scan errors, incomplete observations and
ambiguous targets make the advisory new-violation budget inconclusive. The
budget only counts reported candidate-only violations and new violations at
a matched target, never verified new accessibility defects.

## Lighthouse: compare the saved lab measurements and audit evidence

    python -m coverwhy_web_quality lighthouse before.json after.json --json
    python -m coverwhy_web_quality lighthouse before.json after.json --confirm-comparable --max-lcp-increase-ms 200 --max-cls-increase 0.05 --max-tbt-increase-ms 50 --max-new-a11y-failures 0

The supported strict LHR subset uses compatible fields from major versions
6–13: audit ID, score, scoreDisplayMode, numeric value/unit, category score
and explicit audit membership/weights, recorded page, device, throttling and
settings. Binary pass/fail, numeric/metric-savings scores, manual,
not-applicable, informative, error and absent states remain separate.
A missing or failed audit is never interpreted as a pass. Category score
comparisons are withheld when reported category audit weights/membership
differ. The accessibility review budget concerns only reported binary
pass-to-fail transitions; unchanged manual checks still require manual
review and do not certify the page. Changes in binary audit availability,
scope, runtime warnings/errors or missing metadata preclude a conclusive
budget.

LCP and TBT use the producer's millisecond values; CLS uses unitless values.
Unrecognized units or unavailable numeric metrics are not converted or
fabricated. Lower observed metric values are improvement candidates only,
not significance or evidence of a faster field experience. In particular,
Lighthouse simulated throttling can report modeled lab estimates, and TBT
is not INP. The optional absolute change budgets are advisory, require explicit
matching run attestation, matching settings plus recorded navigation mode and
available measurements. A different measured benchmarkIndex is surfaced as
a calibration warning, not a different fixed browser setting; review repeated
runs and unrecorded machine variability. No value or score proves causal
performance improvements.

## Privacy and limits

By default, rule, audit and target IDs are comparison-local slots. Explicit
--show-identifiers includes untrusted reported rule/audit IDs and selectors for
private local review only. It never reveals recorded URLs, HTML, error
messages, action hints, raw settings, page source or check data. Use --json
for retained structured references. Review before sharing even aggregate
reports. Top observed new violations or binary failures and ambiguity are
prioritized. Detail rows are capped and omissions counted.

Input is UTF-8 JSON (16 MiB, 64 levels, 750,000 structural tokens, 10,000
axe rules, 50,000 axe nodes, 20,000 Lighthouse audits and 50,000 category
audit references). Duplicate JSON members, malformed field types, ambiguous
consumed schema inconsistencies and unsupported scoring modes fail closed.
These are supported subsets rather than exhaustive producer schema validators.
Input must be explicitly selected local regular files, or one redirected
stdin; no final symlink, device or remote URL is opened.

Exit 0 is advisory analysis output, even when a budget is exceeded or
comparison is inconclusive. Invalid/unsupported input exits 2 with no
partial output. Never wire this return code directly into an automated gate.

## Producer evidence

Actual axe-core 4.13.0 structured v1 output was generated using jsdom 26.1.0
against a controlled synthetic HTML page, with just image-alt, button-name
and html-has-lang selected. The candidate removed the image alternative text
and the button name. Two matched targets acquired observed violations while
the language check stayed passed. This is DOM-only axe execution, **not**
browser/layout or color-contrast testing; jsdom provenance is explicit in
reports. The existing Chromium wrapper lacked its executable and the
Playwright browser download returned an access denial. No external page
was scanned.

See the [example fixture notes](../examples/web-quality/README.md). The
Lighthouse 6.0.0 official upstream fixture was projected to consumed fields,
with synthetic URL substitutions and descriptions/HTML omitted. It retains
142 audit records, recorded LCP 4927.278 ms, CLS 0.42 and TBT
116.79800000000023 ms. As this legacy fixture lacks a recorded navigation mode,
its metric budgets remain inconclusive. Modern result shapes are synthetic
schema-based fixtures; no Lighthouse browser audit was run.

Schema references:
- [axe-core API result contract and resultTypes](https://github.com/dequelabs/axe-core/blob/a2d21d2becd4d3c6fe391b5b54f48b71119e744d/doc/API.md)
- [axe-core result types](https://github.com/dequelabs/axe-core/blob/a2d21d2becd4d3c6fe391b5b54f48b71119e744d/axe.d.ts)
- [Lighthouse LHR types](https://github.com/GoogleChrome/lighthouse/blob/f4d6ae061d5d8110794ab450d1e9957be8b9edea/types/lhr/lhr.d.ts)
- [Lighthouse audit scoring modes](https://github.com/GoogleChrome/lighthouse/blob/f4d6ae061d5d8110794ab450d1e9957be8b9edea/types/lhr/audit-result.d.ts)
