# Use your own changed-line quality checker (preview)

CoverWhy's built-in saved-report formats and fixed audited checker runner remain
available. If you already use a different static analyzer or your team has a
custom policy checker, there are three extension routes:

| Route | What it does | Clean gate eligibility |
| --- | --- | --- |
| `custom-json` | Read a neutral diagnostic JSON report emitted by a developer-run tool or a reviewed adapter. | Explicit complete-scope attestation, exact canonical analyzed files, version/configuration/revision receipt, and verified candidate patch/source. |
| `mapped-json` | Map a bounded third-party JSON record array using explicit local field paths, coordinate bases and severity mappings. | Advisory only. A mapping never establishes complete source or checker scope. |
| Explicit trusted external executable | Opt in to run a single reviewed, SHA-pinned executable on private copies of explicitly named files. | Only its validated neutral report, with matching copied-file inventory and separate caller attestation. Mapped output is still advisory. |

No new checker is automatically downloaded, discovered or executed. Saved JSON
is the recommended route, especially for ordinary repository CI or untrusted
source. The executable route is deliberately opt-in and is **not a sandbox**;
a trusted wrapper and all of its dependencies/interpreter have local process
privileges. It does not provide a network firewall or an OS memory sandbox.
Do not point it at scripts from an unreviewed repository, arbitrary installed
plugins, or shell command strings. There is no promise of loading
`diff_cover` Python entry-point plugins directly.

## Neutral report contract

The exact top-level fields are:

```json
{
  "schema": "coverwhy-custom-diagnostics-v1",
  "tool": {"id": "your-checker", "version": "1.2.3"},
  "coordinate_system": "one-based-end-exclusive",
  "source_revision": null,
  "configuration_sha256": null,
  "scope": {"complete": false, "analyzed_files": null},
  "findings": [
    {
      "path": "src/example.sql",
      "line": 12,
      "column": 5,
      "end_line": 12,
      "end_column": 8,
      "code": "TEAM001",
      "severity": "warning",
      "message": "Example diagnostic, not displayed by default."
    }
  ]
}
```

All fields are explicit. Use an ASCII tool ID and stable producer version.
Paths must be canonical, repository-relative slash paths, not absolute paths,
URLs, parent traversals or basename guesses. Coordinates are positive, 1-based,
with exclusive end coordinate; absent line/column/end and rule information use
null, never invented locations. Severity uses the supported neutral labels:
`error`, `warning`, `note`, `info`, `none`, or `unspecified`. Convert the
producer's conventions precisely; do not infer a range from an ambiguous
message, nor treat code severity as a coverage metric.

Fill `source_revision` with the actual full 40/64 lowercase hex source revision
and `configuration_sha256` with the SHA-256 of the actual rule/configuration
receipt you reviewed. A complete scope includes canonical paths of **every**
analyzed file, including clean files. A native parser's diagnostic list or file
count alone does not prove that inventory. Set `scope.complete` true only when
the actual invocation, result integrity and selected analysis scope justify it;
otherwise keep false. The receipt binds a claimed revision/settings; source
hunk verification is not independent report provenance.

From a locally reviewed 0.8 candidate checkout or installed candidate:

```sh
python -m coverwhy_changed_quality report.json changes.patch --format custom-json \
  --source-root . --attest-complete-scope --max-changed-findings 0
```

Without an explicitly requested gate, successful parsing is advisory (exit 0),
even if a finding or incomplete evidence is reported. A requested gate exits 1
on a threshold breach or inadequate attested evidence, exit 2 for invalid or
unsupported input. No measured scope is not an automatic passing score.
A finding on a changed textual line is not proof of a newly introduced
semantic defect; an outside-line finding is not proof it existed previously.
Keep native tool exit status/gates separately.

## Three concrete integrations

These cases use small **self-authored controlled** Git patches, not results from
external adopters. Each has an unchanged first line with a diagnostic, and an
inserted second line with a separate diagnostic. For each matching complete
neutral report, the expected attribution is one changed finding, one
outside-changed-line finding, no unresolved findings; the zero-finding budget
fails and the one-finding budget can pass only after explicit complete-scope
attestation and successful source verification. These are the acceptance
oracles, not claims of already verified integration in the published package.

### SQLFluff: SQL migrations or query style (nested native JSON)

Run your reviewed SQLFluff environment directly, outside CoverWhy. A controlled
native run used SQLFluff 3.4.2 with only LT01 and ANSI dialect/raw templating:

```sh
sqlfluff lint --ignore-local-config --dialect ansi --templater raw --rules LT01 \
  --format=json query.sql > sqlfluff.json
```

Record and inspect the actual exit code; 1 can mean diagnostics were found, not
that analysis completed. Reject parse/templating/tool errors or missing
inventory. In the controlled case, base source was:

```sql
SELECT  1;
SELECT 2;
```

The candidate inserted `SELECT  3;` at line 2. SQLFluff reported two actual
LT01 double-space findings at lines 1 and 2 (columns 7 through exclusive 9).
This producer emits a nested list of file objects, each with a list of violations;
a developer-run adapter can flatten it to the neutral format. Each record's
`filepath`, `start_line_no`, `start_line_pos`, `end_line_no`, `end_line_pos`,
`code` and `description` map directly in the documented raw ANSI case. Do not
map SQLFluff edit/fix payloads or execute templated SQL. Preserve native
coordinates; inspect different producer versions and dialects first.

For example, after a successful reviewed LT01-only run, use the following
small translator for this **specific one-file fixture**. Pass full actual Git
revision and actual checked configuration receipt digest as arguments;
the explicit scope in this example does not generalize to skipped files or
other rule configurations.

```python
import json
import sys
from pathlib import Path

native = json.loads(Path(sys.argv[1]).read_text(encoding="utf-8"))
revision, config_sha = sys.argv[2:4]
assert len(native) == 1 and native[0]["filepath"] == "query.sql"
findings = []
for v in native[0]["violations"]:
    assert v["code"] == "LT01" and type(v["warning"]) is bool
    findings.append({
        "path": "query.sql",
        "line": v["start_line_no"], "column": v["start_line_pos"],
        "end_line": v["end_line_no"], "end_column": v["end_line_pos"],
        "code": v["code"],
        "severity": "warning" if v["warning"] else "unspecified",
        "message": v["description"],
    })
print(json.dumps({
    "schema": "coverwhy-custom-diagnostics-v1",
    "tool": {"id": "sqlfluff-lt01", "version": "3.4.2"},
    "coordinate_system": "one-based-end-exclusive",
    "source_revision": revision, "configuration_sha256": config_sha,
    "scope": {"complete": True, "analyzed_files": ["query.sql"]},
    "findings": findings,
}))
```

This translator assumes known reviewed fixture output. For an unknown or
incomplete run do not set the complete flag. Review a real adapter's strict
shape, size, limits and error handling before accepting untrusted native reports.

### Pyright: type errors (declarative JSON mapping)

Pyright 1.1.405 produced a real `--outputjson` report from a self-authored
one-file `pyrightconfig.json` with `include: ["typed.py"]`,
`typeCheckingMode: "basic"`, and Python 3.12. Base file
`x: int = "old"` had one error. Candidate added `y: int = "new"`:
the native report contains two `reportAssignmentType` errors in
`generalDiagnostics`, zero-based starts (0,9) and (1,9), exclusive ends (0,14)
and (1,14). The type-checker does not execute this Python source.

Save this mapping as `pyright-map.json`, replacing `/absolute/project` with
the exact absolute report-path prefix used by the producer. Mappings do not run
expressions, regexes, modules or checker code.

```json
{
  "schema": "coverwhy-checker-map-v1",
  "tool": {"id": "pyright", "version": "1.1.405"},
  "rows": ["generalDiagnostics"],
  "fields": {
    "path": {"path": ["file"], "allow_missing": false},
    "line": {"path": ["range", "start", "line"], "allow_missing": false},
    "column": {"path": ["range", "start", "character"], "allow_missing": false},
    "end_line": {"path": ["range", "end", "line"], "allow_missing": false},
    "end_column": {"path": ["range", "end", "character"], "allow_missing": false},
    "code": {"path": ["rule"], "allow_missing": false},
    "severity": {"path": ["severity"], "allow_missing": false},
    "message": {"path": ["message"], "allow_missing": false}
  },
  "coordinate_system": {"line_base": 0, "column_base": 0, "end": "exclusive"},
  "report_root": "/absolute/project",
  "normalize_separators": false,
  "severity_map": {"error": "error", "warning": "warning", "information": "info"},
  "analyzed_files": null
}
```

```sh
pyright --project pyrightconfig.json --outputjson > pyright.json
python -m coverwhy_changed_quality pyright.json changes.patch --format mapped-json \
  --checker-map pyright-map.json --source-root .
```

A diagnostic array with two rows and even a native `filesAnalyzed` count are
not proof every selected file was analyzed. The mapped result remains advisory;
adding a gate or complete-scope flag cannot make it pass. For a legitimate
complete reviewed invocation, a separate trusted adapter may generate the
neutral document with the exact full inventory (including clean files),
configuration/revision and one-based positions. That is a separate caller
attestation, not automatic promotion of mapped evidence.

### Custom Dockerfile convention checker (trusted local executable)

A team can implement a narrow local policy, for example forbidding literal
`:latest` in **simple** Dockerfile FROM instructions. This is an independent
self-authored demo, not Hadolint compatibility and not a comprehensive
Dockerfile parser or security scanner. A controlled patch changes
`FROM alpine:latest AS build\n# retired stage` by inserting
`FROM busybox:latest AS run` on line 2. The demo reports distinct rule
`IMAGE001` findings at lines 1 and 2. Never execute the Dockerfile.

A reviewed adapter executable receives the supplied argument tokens followed
by the explicit copied source files (such as `./Dockerfile`), working in their
private copied-source root. The wrapper must produce only neutral JSON stdout,
use no unexpected stderr, and return 0 or 1 with consistent report evidence.
For an explicit POSIX execution example using your own reviewed wrapper,
prepare an ordinary executable file with an absolute trusted interpreter
shebang; do not rely on `/usr/bin/env`, since PATH is stripped. Compute its
exact SHA-256. Pass the actual copied-source revision and configuration digest
as argument tokens. No raw command or shell interpolation is accepted by the
launcher.

```sh
python -m coverwhy_external_quality_cli changes.patch \
  --trusted-executable /absolute/reviewed/image-tag-policy \
  --trusted-executable-sha256 "$CHECKER_SHA256" \
  --trusted-arg=--source-revision --trusted-arg="$SOURCE_REVISION" \
  --trusted-arg=--configuration-sha256 --trusted-arg="$CONFIG_SHA256" \
  --trusted-source Dockerfile --source-root . --format custom-json \
  --attest-trusted-execution --attest-complete-scope --max-changed-findings 0
```

The reviewed wrapper needs no network, shell, checker installation or source
execution: read the supplied bounded source(s), examine only your declared
rule(s), return exact canonical relative file inventory and neutral findings.
For a larger policy language, use the team's genuine trusted producer rather
than copying a regex-based demonstration. This checks only the declared local
rule, not all semantic Dockerfile correctness. For recommended deployment,
run the wrapper separately in your reviewed CI environment, save the neutral
report and use the offline `custom-json` path. For untrusted tool/runtime/source,
do not use the executable lane.

## Comparison with diff-quality and boundaries

diff-quality 12.0.0 can load plugins via the `diff_cover` setuptools entry
point group and an implementation of `diff_cover_report_quality`; it supports
plugin factory `reports` and `options` inputs. SQLFluff actually registers
this interface. In the real controlled SQLFluff 3.4.2 output above, the installed
diff-quality 12.0.0 plug-in, using the saved JSON and the actual Git patch,
reported exactly one changed violated line (line 2), zero percent quality and
a failing 100-percent threshold. This is real competitor capability, not a
claim all checkers have such a plug-in. Sources: [diff-cover 12 interface](https://github.com/Bachmann1234/diff_cover/blob/77c0cc0df2bd449d4245c19ed39a75a1ed9d3742/README.rst),
[diff-quality entry-point loading](https://github.com/Bachmann1234/diff_cover/blob/77c0cc0df2bd449d4245c19ed39a75a1ed9d3742/diff_cover/diff_quality_tool.py),
[SQLFluff plug-in](https://github.com/sqlfluff/sqlfluff/blob/main/src/sqlfluff/diff_quality_plugin.py).

CoverWhy custom report extension is not binary/API-compatible with that plug-in
system. It separates reported diagnostics from completeness/provenance and
does not grant a clean score based on a successful arbitrary parser. The
user-controlled trusted executable and data-only route expose broader checker
flexibility without auto-importing unrelated installed plugins. These are
preview features; no production release, arbitrary-plugin sandbox, portable
native execution, or external adoption claims.
