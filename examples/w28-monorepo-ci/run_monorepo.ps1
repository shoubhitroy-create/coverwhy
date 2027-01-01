# Static-only PowerShell wrapper around run_monorepo.py.
# Status: static_only / untested_offline (pwsh is not executed on this Linux runner).
param(
    [Parameter(ValueFromRemainingArguments = $true)]
    [string[]]$RunnerArgs
)

$ErrorActionPreference = "Stop"
$ScriptDir = Split-Path -Parent $MyInvocation.MyCommand.Path
$PythonBin = if ($env:PYTHON_BIN) { $env:PYTHON_BIN } else { "python" }

& $PythonBin (Join-Path $ScriptDir "run_monorepo.py") @RunnerArgs
exit $LASTEXITCODE
