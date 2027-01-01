# Reproducible offline baseline/head report pair runner (PowerShell).
# Does NOT assume bash on Windows.
# Note: pwsh is unavailable on the Linux authoring host; this script is
# validated statically only until executed on Windows / PowerShell 7+.
[CmdletBinding()]
param(
    [string]$OutDir,
    [string]$Verify,
    [ValidateSet("all", "python", "node", "go", "java", "dotnet")]
    [string]$Language = "all",
    [ValidateSet("all", "missing_scope", "changed_lines", "test_skip_failure", "absent_shard", "baseline_update", "safe_comparison")]
    [string]$Scenario = "all",
    [string]$CoverWhyRoot,
    [string]$PythonBin,
    [string]$CoverageBin,
    [string]$PytestBin,
    [string]$NodeBin,
    [string]$GoBin,
    [switch]$Json
)

Set-StrictMode -Version Latest
$ErrorActionPreference = "Stop"

if ([string]::IsNullOrWhiteSpace($OutDir) -eq [string]::IsNullOrWhiteSpace($Verify)) {
    Write-Error "Specify exactly one of -OutDir <new-dir> or -Verify <existing-dir>."
    exit 2
}

$ScriptDir = Split-Path -Parent $MyInvocation.MyCommand.Path
$ProducePy = Join-Path $ScriptDir "produce.py"

$PyExe = $null
if (-not [string]::IsNullOrWhiteSpace($PythonBin)) {
    $PyExe = $PythonBin
} elseif (Get-Command python3 -ErrorAction SilentlyContinue) {
    $PyExe = (Get-Command python3).Source
} elseif (Get-Command python -ErrorAction SilentlyContinue) {
    $PyExe = (Get-Command python).Source
} elseif (Get-Command py -ErrorAction SilentlyContinue) {
    $PyExe = (Get-Command py).Source
} else {
    Write-Error "error: python3, python, or py is required on PATH."
    exit 2
}

$env:PYTHONDONTWRITEBYTECODE = "1"
$env:PIP_NO_INDEX = "1"
$env:GOPROXY = "off"
$env:GOSUMDB = "off"
$env:GOTELEMETRY = "off"

$ArgsList = @($ProducePy)
if (-not [string]::IsNullOrWhiteSpace($Verify)) {
    $ArgsList += @("--verify", $Verify)
} else {
    $ArgsList += @("--out-dir", $OutDir, "--language", $Language, "--scenario", $Scenario)
}
if (-not [string]::IsNullOrWhiteSpace($CoverWhyRoot)) { $ArgsList += @("--coverwhy-root", $CoverWhyRoot) }
if (-not [string]::IsNullOrWhiteSpace($PythonBin))    { $ArgsList += @("--python-bin", $PythonBin) }
if (-not [string]::IsNullOrWhiteSpace($CoverageBin))  { $ArgsList += @("--coverage-bin", $CoverageBin) }
if (-not [string]::IsNullOrWhiteSpace($PytestBin))    { $ArgsList += @("--pytest-bin", $PytestBin) }
if (-not [string]::IsNullOrWhiteSpace($NodeBin))      { $ArgsList += @("--node-bin", $NodeBin) }
if (-not [string]::IsNullOrWhiteSpace($GoBin))        { $ArgsList += @("--go-bin", $GoBin) }
if ($Json.IsPresent) { $ArgsList += "--json" }

& $PyExe @ArgsList
exit $LASTEXITCODE
