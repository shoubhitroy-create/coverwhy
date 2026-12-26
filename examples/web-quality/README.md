# Saved web report examples

lhr-official-v6-projection.json is a minimized projection of the existing
official Lighthouse upstream test fixture:

https://github.com/GoogleChrome/lighthouse/blob/f4d6ae061d5d8110794ab450d1e9957be8b9edea/report/test-assets/lhr-6.0.0.json

Upstream blob SHA: 5c91b60ccaf69b98529012558300b727dbd60343.
The upstream project is Apache-2.0 licensed. Its license is included here.
Changes: original page URLs replaced with a synthetic example.invalid URI;
HTML, messages, screenshots and other unconsumed metadata removed; numerical
scores/metrics, consumed audit fields, settings, environment and membership
weights retained. This is not a scan performed by CoverWhy.

axe-native-before.json and axe-native-after.json are consumed-field projections
of actual axe-core 4.13.0 runs executed in jsdom 26.1.0 on locally constructed
synthetic HTML. Three selected rules: image-alt, button-name, html-has-lang.
The before page has a named button and image alt text; the candidate removes
both. Actual native report counts were three passing rules before, then two
violations and one pass after. Full native JSON was parsed and produced the
same counts as these projections. No HTML or arbitrary messages are retained.
This is explicitly DOM-only evidence, not a native browser accessibility scan.

lhr-synthetic-before.json and lhr-synthetic-after.json are hand-authored using
the documented modern Lighthouse result shape. They illustrate LCP 1000→1400ms,
CLS 0.10→0.12, TBT 100→80ms and one binary accessibility audit changing from
passed to failed. No actual performance measurement or external scan produced
these values.

Example commands from the repository root:

    python -m coverwhy_web_quality axe examples/web-quality/axe-native-before.json examples/web-quality/axe-native-after.json
    python -m coverwhy_web_quality lighthouse examples/web-quality/lhr-synthetic-before.json examples/web-quality/lhr-synthetic-after.json
