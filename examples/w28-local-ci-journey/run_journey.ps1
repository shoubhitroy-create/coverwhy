<#
.SYNOPSIS
  PowerShell wrapper for the W28 local CI journey.

.NOTES
  STATIC-ONLY ON LINUX (pwsh unavailable in the Linux verification environment).
  This script has NOT been runtime-executed on Windows and is queued for
  Gemini Windows vetting before being claimed as Windows-verified.
  Safe to invoke from any working directory outside the checkout.
#>
[CmdletBinding()]
param(
    [Parameter(Mandatory = $true)]
    [string]$OutDir,

    [ValidateSet('full_pass', 'partial_group', 'duplicate_shard', 'native_failure', 'wrong_workspace', 'missing_tool')]
    [string]$Scenario = 'full_pass',

    [string]$Python = 'python',

    [string]$GoCmd = '',

    [string]$GitCmd = ''
)

Set-StrictMode -Version Latest
$ErrorActionPreference = 'Stop'

$ScriptDir = Split-Path -Parent $MyInvocation.MyCommand.Path
$RepoRoot = (Resolve-Path (Join-Path $ScriptDir '..\..')).Path
$Runner = Join-Path $RepoRoot 'scripts\w28_local_ci_journey.py'
$Inventory = Join-Path $ScriptDir 'expected_inventory.json'
$FixtureDir = Join-Path $ScriptDir 'fixture'

if (-not (Get-Command $Python -ErrorAction SilentlyContinue)) {
    Write-Error "Python executable '$Python' not found on PATH (install Python 3.9+)."
    exit 2
}

if (Test-Path -LiteralPath $OutDir) {
    $Item = Get-Item -LiteralPath $OutDir -Force
    if ($Item.Attributes -band [System.IO.FileAttributes]::ReparsePoint) {
        Write-Error "Refusing symlink/reparse-point output directory: $OutDir"
        exit 2
    }
    Write-Error "Refusing existing output directory/file: $OutDir (choose a fresh path)."
    exit 2
}

$env:PYTHONDONTWRITEBYTECODE = '1'
$env:GOPROXY = 'off'
$env:GOSUMDB = 'off'
$env:GOTOOLCHAIN = 'local'

$ArgsList = @(
    '-B',
    $Runner,
    '--scenario', $Scenario,
    '--out-dir', $OutDir,
    '--repo-root', $RepoRoot,
    '--inventory', $Inventory,
    '--fixture-dir', $FixtureDir
)

if ($GoCmd -ne '') {
    $ArgsList += @('--go-cmd', $GoCmd)
}
if ($GitCmd -ne '') {
    $ArgsList += @('--git-cmd', $GitCmd)
}

& $Python @ArgsList
$ExitCode = $LASTEXITCODE
exit $ExitCode
