# Static-only PowerShell wrapper for examples/bulk-ci-workflow.
# Status: static_syntax_only / pwsh_unverified_on_linux_host
# Executes the exact same scripts/coverwhy_ci_workflow.py CLI on Windows/pwsh.
param(
    [Parameter(Mandatory=$true)][string]$WorkDir,
    [Parameter(Mandatory=$true)][string]$OutDir,
    [string]$CacheDir = ""
)
$ErrorActionPreference = "Stop"
if (Test-Path -LiteralPath $OutDir) {
    Write-Error "out-dir already exists (single-use refusal): $OutDir"
    exit 2
}
$RepoRoot = Resolve-Path (Join-Path $PSScriptRoot "..\..")
$ArgsList = @(
    "-B", (Join-Path $RepoRoot "scripts\coverwhy_ci_workflow.py"),
    "run",
    "--root", $WorkDir,
    "--config", "workflow-config.json",
    "--jobs-manifest", (Join-Path $WorkDir "jobs-manifest.json"),
    "--out-dir", $OutDir,
    "--json"
)
if ($CacheDir -ne "") {
    $ArgsList += @("--cache-dir", $CacheDir)
}
& python3 @ArgsList
exit $LASTEXITCODE
