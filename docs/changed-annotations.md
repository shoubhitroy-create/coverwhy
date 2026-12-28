# Optional standalone GitHub annotation projection

This experimental standalone command converts an explicitly saved CoverWhy diff/quality result, a corresponding saved textual Git patch, and a local candidate source root into bounded advisory annotations. It never contacts GitHub, opens external URLs, uploads source, creates a PR comment or posts automatically. JSON is the default, and GitHub workflow command text is an explicit opt-in. The command succeeds if projection is valid irrespective of the original coverage/quality gate; preserve the analyzer's own exit status.

For example, first produce a genuine changed-quality saved report with the existing standalone analyzer:

    python -m coverwhy_changed_quality examples/changed-quality-adapters/flake8.txt examples/changed-quality-adapters/python.patch --format flake8 --source-root examples/changed-quality-adapters --show-identifiers > review.json

Then generate workflow command text:

    python -m coverwhy_annotations review.json examples/changed-quality-adapters/python.patch --source-root examples/changed-quality-adapters --output-format github

This emits one fixed warning on x.py line 2. The two native Flake8 findings on the same line are intentionally projected as one annotation. The original JSON retains both findings. Quality paths are withheld by default by the analyzer; explicit --show-identifiers is necessary to project an exact changed finding. Changed-line and branch reports retain source-relative paths. Exact file paths are intentionally visible in both projection formats; review them before sharing. Protected/private path spellings are rejected by the existing safe reader.

Coverage projection marks reported uncovered candidate changed lines and separately labels missed recorded branch outcomes, not existing losses, branchless or unknown measurements. Quality projection marks the first verified changed line intersecting a reported finding range. There are at most 100 sorted unique path/line/kind annotations; the JSON records omitted annotations. The parent result's saved counters and metric consistency are checked, and every emitted path and coordinate must match an added textual patch line and its candidate source hunk including context. Missing/mismatched/symlink source, ambiguous or non-candidate coordinates, malformed result or duplicate JSON members are rejected. No independent producer-to-commit provenance is asserted by this projection.

GitHub workflow command property fields escape percent, CR, LF, colon and comma; annotation messages are fixed strings, not tool output, path snippets or arbitrary metadata. JSON can optionally add --redacted-source-context, an indentation-capped placeholder with all actual source characters withheld. Raw snippets are intentionally unsupported because source may contain secrets that no pattern recognizer can reliably detect. Redacted context is forbidden in GitHub output. No source text or checker message is included in workflow commands or default JSON.

Native replay tests cover JaCoCo, OpenClover, LCOV, Cobertura and Flake8 using the captured controlled producer fixtures. Native platform verification remains separate. The module needs explicit packaging and integration review before claiming installed availability.
