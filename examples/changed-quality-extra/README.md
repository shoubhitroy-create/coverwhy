# Native extra checker fixture captures

Pinned mypy 1.17.1, Pydocstyle 6.3.0, and official ShellCheck 0.10.0 (Linux x86_64). These are intentionally failing static-analysis inputs; source is not executed.

    python -m mypy --config-file local-mypy.ini --no-incremental --no-error-summary --show-column-numbers --show-error-codes --no-pretty --no-color-output typed.py > mypy.txt
    python -m mypy --config-file local-mypy.ini --no-incremental --output=json typed.py > mypy.json
    shellcheck --norc --format=json example.sh > shellcheck.json
    shellcheck --norc --format=json1 example.sh > shellcheck-json1.json
    shellcheck --norc --format=gcc example.sh > shellcheck-gcc.txt
    python -m pydocstyle --select=D103 docs.py > pydocstyle.txt

The controlled saved patches introduce one diagnostic each, alongside a diagnostic outside added lines. Native reports are captured verbatim. The mypy JSON extension names NDJSON, not one array. The patch fixtures represent controlled changes, not upstream project modifications. No native checker executable is checked in.
