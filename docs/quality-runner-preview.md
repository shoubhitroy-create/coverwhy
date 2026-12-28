# Optional isolated changed-quality checker runner (preview)

The saved-report checker lane remains the default. This additive Python API runs one fixed locally installed trusted tool after explicit caller opt-in:

    from pathlib import Path
    from coverwhy_quality_runner import run_changed_quality
    result = run_changed_quality(
        Path("examples/changed-quality-adapters"),
        ["x.py"],
        Path("examples/changed-quality-adapters/python.patch").read_bytes(),
        "ruff", trusted_source_and_tools=True,
        max_changed_findings=0,
    )
    assert result["changed_quality_gate"]["status"] == "fail"

Supported exactly: trusted existing Python environment's Ruff native binary (check --isolated --no-cache --ignore-noqa --select F --output-format json), Pyflakes (python -I -B -m pyflakes, default static checks), audited stock Flake8 7.3.0, and audited stock Pycodestyle 2.14.0 (see below). No arbitrary executable path, shell, option string, auto-install, plugin configuration, source import, automatic repository discovery or source execution. The actual static checker may differ from your team's configured CI checker. Pycodestyle uses the pinned native API with its configuration reader and noqa suppression disabled; it does not invoke the ordinary config-reading CLI. Other checkers besides these four are saved-report-only.

The caller must trust the source and already-installed checker environment. This is not a security sandbox for a hostile checker/package or operating system and does not enforce a network firewall or memory sandbox. No network operation is requested. The environment is stripped to fixed local settings; project configuration and Python modules are not copied. Ruff binary is taken from the current trusted interpreter's script directory rather than PATH; Pyflakes, stock Flake8, and stock Pycodestyle are loaded in isolated Python mode. The tool only sees private copies of explicitly selected .py files under a temporary folder. Selected paths are portable bounded relative paths; links, private filenames, traversal, option-like names, non-Python files and case-insensitive aliases are rejected. No recursive scanning or source execution.

Limits: maximum 128 files, 1 MiB each, 16 MiB aggregate source, 2 MiB captured stdout/stderr per invocation, 16 MiB aggregate captured report, bounded total configured invocation time (default 30 seconds, max 60; process termination/cleanup may add bounded delay). Any unexpected diagnostic exit, nonempty stderr, overflow, killed or timed-out process or out-of-scope finding fails closed with a fixed error. Ruff or Flake8 syntax diagnostics make evidence incomplete; Pyflakes syntax errors on stderr and invalid Pycodestyle source fail the run. The snapshot is re-read and hashes checked before comparison; tool invocation is trusted to not modify files and no other process may alter the private temp folder. The receipt records fixed rule family, source count and digest of relative paths+file hashes, not raw source or messages.

A gate still needs complete changed textual hunk evidence and selected analysis scope. Selecting one Python file does not prove other changed files clean. The returned receipt covers only copied files and fixed rules, not the entire project or commit provenance. No production integration or platform guarantee is asserted. The earlier optional native tests ran on Linux with Ruff 0.11.13 and Pyflakes 3.2.0 in a trusted disposable virtual environment, using the documented controlled fixture. The stock Flake8 lane additionally ran on Linux with the exact audited versions below. Native Windows/macOS execution not performed; do not advertise cross-platform verification. The preview packaging inventory includes the optional runner module; final installed-command and independent review verification remain release gates.

Explicit command example (trusted checker already installed):

    python -m coverwhy_quality_runner examples/changed-quality-adapters examples/changed-quality-adapters/python.patch x.py --tool pyflakes --trust-source-and-tools --max-changed-findings 0 --output-format markdown

The explicit attestation flag is mandatory; no default invocation. JSON is the default output, optional Markdown or inert HTML retain the checker receipt, and gate failure returns 1; malformed input or failed invocation returns 2. The module must be included in the final package inventory.

## Stock Flake8, explicitly isolated

This route runs only audited Flake8 **7.3.0** with the already-present, official stock dependencies `pycodestyle 2.14.0`, `pyflakes 3.4.0` and `mccabe 0.7.0`, from the caller's trusted current Python environment. It does not install them. If an installed version differs, a stock plugin descriptor is missing/duplicated, or any extra `flake8.*` plugin entry point exists, execution is refused before importing Flake8. `--isolated` and `--select` alone do not disable Flake8's installed plugin discovery. This check prevents loading arbitrary installed plugin entry points; it does not authenticate a hostile or concurrently modified local environment. Only trusted, stable tool installations are supported.

The command is fixed and performs no repository or user configuration loading, no custom plugin, no shell, no source imports or execution, no network operation and no recursive scanning. It analyzes one explicitly selected copied Python file per process, with jobs fixed to one. It disables both inline and whole-file `noqa`, and clears default file excludes so an explicitly selected file is not silently skipped. Native options are `--isolated --jobs=1 --disable-noqa --select=E,F,W,C90 --ignore=E121,E123,E126,E226,E24,E704,W503,W504 --max-line-length=79 --max-complexity=10 --exclude= --format=default`. The fixed stock rule family is broader than Ruff F or Pyflakes alone (e.g. style `E225` and complexity `C901`), not a claim of your team's configured coverage. Native `E9xx` parser errors are incomplete. Missing versions/plugins or unexpected reporter/exit/stderr return the fixed failure message; use saved reports for other versions or customized linters.

    python -m coverwhy_quality_runner source-root changes.patch src/example.py --tool flake8 --trust-source-and-tools --max-changed-findings 0 --output-format markdown

The native Flake8 7.3.0 Linux replay verified both `F821` diagnoses despite a local configuration, whole-file and inline noqa, and a file under the checker's normally excluded `CVS` directory; zero changed-finding budget failed, one passed. It also found a changed `E225` style issue missed by Pyflakes, a changed `C901` complexity issue, and incomplete syntax evidence for `E999`. JSON, Markdown and HTML retain the same code and privacy semantics. Two separate extra installed entry-point metadata controls (extension and formatter) were rejected with exit 2 without importing their marker module; removing the extra metadata restored the stock run. Windows/macOS require native verification of this new runner and are not claimed here.


## Stock Pycodestyle 2.14.0, no configuration reads

The normal Pycodestyle CLI does not offer an isolated mode and may merge user/project configuration even with an explicit configuration file. Trusted callers may instead select the exact **Pycodestyle 2.14.0** installation. The fixed launcher invokes the pinned native StyleGuide API in an isolated Python subprocess, one explicit copied Python file at a time. It rejects incorrect versions and unexpected Pycodestyle entry-point metadata before importing the checker, checks the stock registry shape, disables the configuration reader before guide creation and disables noqa without editing the source. Stock E/W rules use the fixed stock ignore list and line length 79, with no arbitrary options, external configuration, plugin loading, excludes or recursive discovery. The interpreter validates syntax by compiling the copied bytes without executing them; invalid source fails the run. These controls do not authenticate a hostile installed package or concurrently modified environment.

    python -m coverwhy_quality_runner source-root changes.patch src/example.py --tool pycodestyle --trust-source-and-tools --max-changed-findings 0 --output-format markdown

Use a separately configured checker and saved-report adapter for other versions or policies. Native Windows/macOS not verified.
