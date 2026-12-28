# Synthetic saved locale JSON examples

These small synthetic objects demonstrate the supported nested-string JSON
shape, not native output from a localization vendor or verified translation
quality. Language labels and plural category expectations are explicit
illustrative inputs.

Compare before and after:

```console
python -m coverwhy_i18n_changes changes examples/i18n/en-before.json examples/i18n/en-after.json --source-label en --scope ui --before-target fr examples/i18n/fr-before.json --after-target fr examples/i18n/fr-after.json --plural-spec examples/i18n/plural-spec.json --before-fallback-reference examples/i18n/en-before.json --after-fallback-reference examples/i18n/en-after.json --approved-fallbacks examples/i18n/approved-fallbacks.json --json
```

Expect a shared-key placeholder mismatch, a newly unfilled source key
separate from existing-key completeness, an explicitly expected empty plural
category, and newly observed unapproved exact fallback-reference text
equality. Identical text is not proof of fallback behavior.

See [the localization guide](../../docs/i18n-changes.md).
