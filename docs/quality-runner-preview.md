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

Supported exactly: trusted existing Python environment's Ruff native binary (check --isolated --no-cache --ignore-noqa --select F --output-format json) and Pyflakes (python -I -B -m pyflakes, default static checks). No arbitrary executable path, shell, option string, auto-install, plugin configuration, source import, automatic repository discovery or source execution. The actual static checker may differ from your team's configured CI checker. Pycodestyle is deliberately not invoked because its native configuration reader merges user/project configuration even with a --config argument; use the saved-report adapter instead. Other checkers are saved-report-only.

The caller must trust the source and already-installed checker environment. This is not a security sandbox for a hostile checker/package or operating system and does not enforce a network firewall or memory sandbox. No network operation is requested. The environment is stripped to fixed local settings; project configuration and Python modules are not copied. Ruff binary is taken from the current trusted interpreter's script directory rather than PATH; Pyflakes is loaded in isolated Python mode. The tool only sees private copies of explicitly selected .py files under a temporary folder. Selected paths are portable bounded relative paths; links, private filenames, traversal, option-like names, non-Python files and case-insensitive aliases are rejected. No recursive scanning or source execution.

Limits: maximum 128 files, 1 MiB each, 16 MiB aggregate source, 2 MiB captured stdout/stderr per invocation, 16 MiB aggregate captured report, bounded total configured invocation time (default 30 seconds, max 60; process termination/cleanup may add bounded delay). Any unexpected diagnostic exit, nonempty stderr, overflow, killed or timed-out process or out-of-scope finding fails closed with a fixed error. Ruff syntax diagnostics make evidence incomplete; Pyflakes syntax errors on stderr fail the run. The snapshot is re-read and hashes checked before comparison; tool invocation is trusted to not modify files and no other process may alter the private temp folder. The receipt records fixed rule family, source count and digest of relative paths+file hashes, not raw source or messages.

A gate still needs complete changed textual hunk evidence and selected analysis scope. Selecting one Python file does not prove other changed files clean. The returned receipt covers only copied files and fixed rules, not the entire project or commit provenance. No production integration or platform guarantee is asserted. The optional native tests ran on Linux with Ruff 0.11.13 and Pyflakes 3.2.0 in a trusted disposable virtual environment, using the documented controlled fixture. Native Windows/macOS execution not performed; do not advertise cross-platform verification. The preview packaging inventory includes the optional runner module; final installed-command and independent review verification remain release gates.

Explicit command example (trusted checker already installed):

    python -m coverwhy_quality_runner examples/changed-quality-adapters examples/changed-quality-adapters/python.patch x.py --tool pyflakes --trust-source-and-tools --max-changed-findings 0 --output-format markdown

The explicit attestation flag is mandatory; no default invocation. JSON is the default output, optional Markdown or inert HTML retain the checker receipt, and gate failure returns 1; malformed input or failed invocation returns 2. The module must be included in the final package inventory.
